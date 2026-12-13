#!/usr/bin/env python3
"""Match completed local Chrome PDFs against the included papers of one review."""

import argparse
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata

from ledger import locked_state, read_state
from paper_versions import inventory, register_version
from pdf_archive import archive_pdf, poppler, project_directory, read_pdf_info, signature


DOI = re.compile(r'\b10\.\d{4,9}/[-._;()/:a-z0-9]+', re.I)
REFS = re.compile(r'^\s*(?:\d+\.?\s*)?(?:references|bibliography|参考文献)\s*[:：]?\s*$', re.M | re.I)
BODY = re.compile(r'^\s*(?:(?:[IVX]+|\d+)\s*\.?\s*)?(?:abstract|introduction|摘要|引言)\b', re.M | re.I)
PART = re.compile(r'\b(supplement(?:al|ary)? (?:materials?|information|appendix)|erratum|corrigendum|correction to)\b|补充材料|勘误', re.I)


def norm(value):
    return ''.join(c for c in unicodedata.normalize('NFKC', value).casefold() if c.isalnum())


def doi_id(value):
    match = DOI.search(value or '')
    if not match:
        return ''
    value = match[0].lower().rstrip('.;,')
    while value.endswith(')') and value.count(')') > value.count('('):
        value = value[:-1]
    return value


def download_directory(profile, chrome_root):
    config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    if profile is None:
        chrome_config = Path(os.environ.get('CHROME_CONFIG_HOME') or config)
        configured_root = os.environ.get('CHROME_USER_DATA_DIR')
        root = chrome_root or (Path(configured_root).expanduser() if configured_root else chrome_config / 'google-chrome')
        if not root.is_dir():
            raise ValueError(f'Chrome 配置目录不存在：{root}；可指定 --downloads 或 --file')
        local_state = root / 'Local State'
        active = ''
        if local_state.is_file():
            active = json.loads(local_state.read_text(encoding='utf-8')).get('profile', {}).get('last_used', '')
        if active and Path(active).name == active and (root / active / 'Preferences').is_file():
            profile = root / active
        else:
            profiles = sorted(path.parent for path in root.glob('*/Preferences'))
            if len(profiles) != 1:
                raise ValueError('无法唯一确定当前配置，请用 --profile 指定含 Preferences 的目录或用 --downloads')
            profile = profiles[0]
    preferences = json.loads((profile / 'Preferences').read_text(encoding='utf-8'))
    location = preferences.get('download', {}).get('default_directory')
    if location:
        home = Path(str(location).replace('${home}', str(Path.home()))
                    .replace('${HOME}', str(Path.home())).replace('$HOME', str(Path.home()))).expanduser()
        if not home.is_absolute():
            raise ValueError('Chrome 下载路径不是绝对路径；请指定 --downloads')
        return home
    user_dirs = config / 'user-dirs.dirs'
    if user_dirs.is_file():
        match = re.search(r'^XDG_DOWNLOAD_DIR="([^"\n]+)"', user_dirs.read_text(encoding='utf-8'), re.M)
        if match:
            folder = Path(match[1].replace('$HOME', str(Path.home()))).expanduser()
            if folder.is_absolute():
                return folder
    return Path.home() / 'Downloads'


@lru_cache(maxsize=4096)
def hash_file(path, signature_at_start):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    if signature(path) != signature_at_start:
        raise ValueError('核对期间文件已改变，待下载完成后重试')
    return digest.hexdigest()


def sha(path):
    return hash_file(path, signature(path))


def inspect_file(path):
    initial = signature(path)
    if path.suffix.casefold() != '.pdf' or Path(str(path) + '.crdownload').exists():
        raise ValueError('只处理已下载完成的 .pdf')
    info = read_pdf_info(path)
    text = poppler('pdftotext', '-f', '1', '-l', '1', '-layout', '-enc', 'UTF-8', str(path), '-')
    text = REFS.split(text, 1)[0]
    body_start = BODY.search(text)
    header = text[:body_start.start()] if body_start else text
    lines = [line.strip() for line in header.splitlines() if line.strip()][:30]
    # Only use front matter or a standalone identifier line. A prose citation in
    # the abstract or introduction cannot select another paper with the same title.
    doi_lines = list(lines) if body_start else []
    for line in text.splitlines():
        if re.fullmatch(r'\s*(?:(?:doi|digital object identifier)\s*[:：]?\s*)?'
                        r'(?:https?://(?:dx\.)?doi\.org/)?10\.\d{4,9}/\S+\s*', line, re.I):
            doi_lines.append(line)
    title_lines = set()
    for start in range(len(lines)):
        for count in range(1, min(7, len(lines) - start) + 1):
            title_lines.add(norm(' '.join(lines[start:start + count])))
    metadata = dict(re.findall(r'^(Title|Author):\s*([^\n]*)$', info, re.M))
    digest = hash_file(path, initial)
    if signature(path) != initial:
        raise ValueError('读取期间文件已改变，待下载完成后重试')
    return dict(sha256=digest, title_lines=title_lines, metadata_title=norm(metadata.get('Title', '')),
                author_text=' '.join(lines),
                dois={doi_id(m[0]) for line in doi_lines for m in DOI.finditer(line)},
                companion=bool(PART.search(' '.join([metadata.get('Title', ''), *lines[:6]]))))


def author_match(authors, text):
    if isinstance(authors, str):
        authors = re.split(r';|,|、|\band\b', authors, flags=re.I)
    return any(len(norm(name)) >= 4 and norm(name) in norm(text) for name in (authors or []))


def catalogue(state, directory):
    papers = {key: p for key, p in state['papers'].items() if p['screening'] == 'include'}
    histories, hashes = {}, {}
    for key, paper in papers.items():
        history = inventory(paper, directory)
        histories[key] = history
        for version_id, version in history['versions'].items():
            digest = version.get('sha256')
            if not digest and version.get('local_path') and version.get('format') != 'html':
                path = directory / Path(version['local_path']).expanduser()
                if path.is_file():
                    try:
                        digest = sha(path)
                    except (ValueError, OSError):
                        continue
            if digest:
                hashes.setdefault(digest, []).append((key, version_id))
    return papers, histories, hashes


def assess(path, identity, catalog, chosen=None):
    papers, histories, hashes = catalog
    known = hashes.get(identity['sha256'], [])
    hash_keys = {key for key, _ in known}
    candidates, exact_title, doi_keys = set(), set(), set()
    corroborated, visible_titles, metadata_titles = set(), set(), set()
    for key, paper in papers.items():
        title = norm(paper['title'])
        known_doi = doi_id(paper.get('doi'))
        page_title = title in identity['title_lines']
        meta_title = title == identity['metadata_title']
        if page_title:
            visible_titles.add(key)
        if meta_title:
            metadata_titles.add(key)
        authors = author_match(paper.get('authors'), identity['author_text'])
        doi_matches = bool(known_doi and known_doi in identity['dois'])
        if doi_matches:
            doi_keys.add(key)
        if page_title or meta_title:
            exact_title.add(key)
            distinctive = len(title) >= 18 or (len(title) >= 8 and any('\u4e00' <= x <= '\u9fff' for x in title))
            if (page_title and (distinctive or authors or doi_matches)) or (meta_title and (authors or doi_matches)):
                corroborated.add(key)
        if page_title or meta_title or doi_matches or title == norm(path.stem):
            candidates.add(key)
    candidates.update(hash_keys)
    selected = None
    reason = '未找到可唯一核对的题名与文献标识'
    if hash_keys:
        if len(hash_keys) == 1:
            selected = next(iter(hash_keys))
            reason = 'SHA-256 与台账记录一致'
    elif (visible_titles and metadata_titles and visible_titles.isdisjoint(metadata_titles)
          or visible_titles and doi_keys and visible_titles.isdisjoint(doi_keys)):
        reason = '首页可见题名与 PDF 题录或首页 DOI 指向不同论文，须核实原件'
    elif identity['companion']:
        reason = '首页疑似补充材料或勘误，需人工确认版本和所属论文'
    elif len(doi_keys) == 1 and doi_keys <= corroborated:
        selected = next(iter(doi_keys))
        reason = '完整题名与首页 DOI 一致'
    elif not doi_keys and len(exact_title) == 1 and exact_title <= corroborated:
        key = next(iter(exact_title))
        if identity['dois'] and doi_id(papers[key].get('doi')):
            reason = '完整题名匹配，但首页 DOI 与台账不符'
        else:
            selected = key
            reason = '唯一完整题名经 PDF 首页或题录佐证'
    if chosen:
        if chosen not in papers:
            raise ValueError(f'指定引用键未纳入：{chosen}')
        if (hash_keys and chosen not in hash_keys) or (selected and selected != chosen):
            raise ValueError(f'显式选择与已核对的唯一论文不符：{chosen}')
        if doi_keys and chosen not in doi_keys and chosen not in visible_titles:
            raise ValueError(f'文件首页含其他纳入条目的 DOI，请复核后再关联：{chosen}')
        selected = chosen
        reason = '已按人工核对指定的引用键关联'
    row = dict(file=str(path), sha256=identity['sha256'])
    if not selected:
        row.update(status='needs_review' if candidates else 'unmatched', reason=reason)
        if candidates:
            row['candidates'] = sorted(candidates)
        return row
    history = histories[selected]
    row.update(status='matched', key=selected, reason=reason, cited_version=history.get('cited_version'),
               pending_gaps={gid: detail for gid, detail in history['figure_table_gaps'].items()
                             if detail['status'] == 'pending'})
    for key, version_id in known:
        if key != selected:
            continue
        v = history['versions'][version_id]
        if v.get('local_path'):
            row['version_id'] = version_id
    return row


def mark_archived(row, catalog, directory, folder):
    version_id = row.get('version_id')
    if not version_id:
        return False
    path = directory / Path(catalog[1][row['key']]['versions'][version_id]['local_path']).expanduser()
    if (path.is_symlink() or path.parent.resolve() != folder
            or not path.is_file() or sha(path) != row['sha256']):
        return False
    row.update(status='already_archived', local_path=str(path.resolve()))
    return True


def import_match(state_path, source, identity, args):
    directory = state_path.parent
    with locked_state(state_path) as state:
        cat = catalogue(state, directory)
        result = assess(source, identity, cat, args.key)
        if result['status'] != 'matched':
            return result
        key = result['key']
        folder = project_directory(state, directory)
        if mark_archived(result, cat, directory, folder):
            return result
        archive = archive_pdf(source, folder, key, state['papers'][key]['title'], identity['sha256'])
        version_id = register_version(state['papers'][key], directory, label=args.label or 'Chrome 下载 PDF（版次待核）',
                                      local_path=str(archive), format='pdf',
                                      sha256=identity['sha256'], prefer_local=True)
        result.update(status='imported', version_id=version_id, local_path=str(archive))
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="review.py match" if argv is not None else None,
                                     description=__doc__)
    parser.add_argument('state', type=Path)
    src = parser.add_mutually_exclusive_group()
    src.add_argument('--file', type=Path, help='匹配一个已完成的 PDF')
    src.add_argument('--downloads', type=Path, help='直接检查此下载目录的 PDF')
    src.add_argument('--profile', type=Path, help='Chrome Profile 目录（含 Preferences）')
    src.add_argument('--chrome-root', type=Path, help='Chrome 用户数据目录（含 Local State）')
    parser.add_argument('--apply', action='store_true', help='将确认匹配的新版本归档并登记；默认只读')
    parser.add_argument('--key', help='人工核对后为 --file 指定纳入论文键')
    parser.add_argument('--label', help='为单个 --file 填写已核实的版本名称')
    args = parser.parse_args(argv)
    if (args.key or args.label) and not args.file:
        parser.error('--key 和 --label 仅适用于单个 --file')
    state_path = args.state.expanduser().resolve()
    try:
        state = read_state(state_path)
        cat = catalogue(state, state_path.parent)
        folder = project_directory(state, state_path.parent)
        if args.file:
            files = [args.file.expanduser().resolve()]
        else:
            directory = args.downloads or download_directory(args.profile, args.chrome_root)
            directory = directory.expanduser().resolve()
            if not directory.is_dir():
                raise ValueError(f'下载目录不存在：{directory}')
            files = sorted(p for p in directory.iterdir() if p.suffix.casefold() == '.pdf' and p.is_file())
        out = []
        failed = False
        for file in files:
            importing = False
            try:
                identity = inspect_file(file)
                row = assess(file, identity, cat, args.key)
                if (row['status'] == 'matched' and not mark_archived(row, cat, state_path.parent, folder)
                        and args.apply):
                    importing = True
                    row = import_match(state_path, file, identity, args)
                out.append(row)
            except (ValueError, OSError) as error:
                out.append(dict(file=str(file), status='import_error' if importing else 'unreadable', reason=str(error)))
                if args.file or importing:
                    failed = True
        print(json.dumps({'files': out}, ensure_ascii=False, indent=2))
        if failed:
            return 1
        return 0
    except (ValueError, OSError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
