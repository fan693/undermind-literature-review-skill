"""Regression tests using synthetic records. Run with the Word exporter's Python."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile


SCRIPTS = Path(__file__).resolve().parents[1]
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class ReviewWorkflow(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def cli(self, script, *args, ok=True):
        result = subprocess.run([sys.executable, SCRIPTS / script, *args],
                                cwd=self.root, capture_output=True, text=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def test_coverage_is_scoped_to_included_records(self):
        state = self.root / 'state.json'
        papers = {}
        for key, decision, evidence in [('Inc', 'include', 'abstract'),
                                       ('Exc', 'exclude', 'fulltext'),
                                       ('Wait', 'candidate', 'fulltext')]:
            papers[key] = {'screening': decision, 'evidence': evidence, 'remote_pdf': True,
                           'upload': 'none', 'upload_rights': 'unknown'}

        def status():
            state.write_text(json.dumps({'schema_version': 1, 'workspace_id': 'test',
                                         'source': 'test', 'papers': papers}))
            return json.loads(self.cli('ledger.py', state, 'status').stdout)

        first = status()
        self.assertEqual(first['evidence']['fulltext'], 2)
        self.assertEqual(first['included']['fulltext_coverage'],
                         {'numerator': 0, 'denominator': 1, 'percent': 0})
        papers['Inc']['evidence'] = 'fulltext'
        papers['Inc']['upload'] = 'verified'
        papers['Inc']['remote_pdf'] = False
        second = status()['included']
        self.assertEqual(second['fulltext_coverage']['percent'], 100)
        self.assertEqual(second['verified_uploads_available'], 0)
        self.assertEqual(second['needs_review'][0]['cite_key'], 'Inc')
        papers['Inc']['screening'] = 'candidate'
        self.assertEqual(status()['included']['fulltext_coverage'],
                         {'numerator': 0, 'denominator': 0, 'percent': None})

    def test_standalone_node_resolves_marked_from_the_skill_checkout(self):
        repo = self.root / 'repo'
        package = repo / 'node_modules' / 'marked'
        package.mkdir(parents=True)
        (package / 'package.json').write_text('{"type":"module","exports":"./index.js"}')
        (package / 'index.js').write_text(
            'export const marked = {parse: s => "<p>" + s + "</p>", parseInline: s => s};')
        scripts = repo / '.agents' / 'skills' / 'undermind-literature-review' / 'scripts'
        scripts.mkdir(parents=True)
        for name in ('export_word.py', 'manuscript.py', 'render_ieee.py', 'verify_word.py'):
            (scripts / name).write_bytes((SCRIPTS / name).read_bytes())
        check = (
            "import sys; from unittest.mock import patch; sys.path.insert(0, sys.argv[1]); "
            "import export_word\n"
            "with patch.object(sys, 'prefix', sys.argv[2]):\n"
            "    body, _, _ = export_word.markdown_parts('from project', '', [])\n"
            "    assert body.find('p').text == 'from project'\n"
        )
        review = self.root / 'separate-review'
        review.mkdir()
        env = dict(os.environ, XDG_CACHE_HOME=str(self.root / 'isolated-cache'))
        result = subprocess.run([sys.executable, '-c', check, scripts, self.root / 'venv/python'],
                                cwd=review, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_local_reference_labels_round_trip_in_word_and_markdown(self):
        from docx import Document

        local = "Ext0123456789abcdefabcd"
        remote = "Exton24"  # A normal author key can start with "Ext".
        draft, refs, matrix, output = (self.root / f for f in
                                       ("review.md", "refs.json", "matrix.md", "review.docx"))
        draft.write_text("Camera studies {{cite:" + remote + "," + local + "}}.")
        refs.write_text(json.dumps({local: "A local paper.", remote: "A library paper."}))
        matrix.write_text(f"| cite_key | page |\n|---|---|\n|{remote}|1|\n|{local}|2|\n")

        numbered = self.cli("render_ieee.py", draft, refs).stdout
        self.assertIn(f"<!-- Undermind: {remote} -->", numbered)
        self.assertIn(f"<!-- Review: {local} -->", numbered)
        args = ("export_word.py", draft, refs, matrix)
        self.cli(*args, "-o", output)
        document = Document(output)
        markers = [run for paragraph in document.paragraphs for run in paragraph.runs if run.font.hidden]
        self.assertEqual([run.text for run in markers], [f"Undermind: {remote}", f"Review: {local}"])
        self.cli(*args, "--check-docx", output)

        # Files generated before local keys received a neutral label still validate.
        markers[1].text = f"Undermind: {local}"
        document.save(output)
        self.cli(*args, "--check-docx", output)
        markers[1].text = f"Review: {remote}"
        document.save(output)
        self.assertIn("隐藏引用键", self.cli(*args, "--check-docx", output, ok=False).stderr)

    def test_checks_body_tables_and_matrix_before_replacing_word(self):
        draft = self.root / 'draft.md'
        references = self.root / 'references.json'
        matrix = self.root / 'matrix.md'
        target = self.root / 'review.docx'
        text = ('# 示例综述\n\n中文正文 {{cite:A12}}。\n\n'
                '另一项研究的结论。\n\n'
                '3. 列表里的来源 {{cite:A12}}\n4. 无引文的第二项\n\n'
                '> 引语中的来源 {{cite:A12}}\n\n---\n\n'
                '| 依据 | 结果 |\n| --- | --- |\n'
                '| 样本 | 只见于表格的研究 {{cite:B13}}；复引 {{cite:A12}}。 |\n')
        matrix_text = ('| 引用键 | 原文位置 |\n| --- | --- |\n'
                       '| A12 | 第 2 页，与 B13 比较 |\n| B13 | 表 3 |\n')
        draft.write_text(text, encoding='utf-8')
        references.write_text(json.dumps({'A12': 'A. Lee, Example A, 2012.',
                                          'B13': 'B. Li, Example B, 2013.'}))
        matrix.write_text(matrix_text, encoding='utf-8')
        args = ('export_word.py', draft, references, matrix)
        self.cli(*args, '-o', target)
        original = target.read_bytes()
        self.cli(*args, '--check-docx', target)
        for edited in (text.replace('{{cite:A12}}', '[1]', 1),
                       text.replace('{{cite:B13}}', '[9]'),
                       text.replace('{{cite:B13}}', '{{cite:Missing}}')):
            draft.write_text(edited, encoding='utf-8')
            self.cli(*args, '-o', target, ok=False)
            self.assertEqual(target.read_bytes(), original)
        draft.write_text(text, encoding='utf-8')
        matrix.write_text(matrix_text.replace('| B13 | 表 3 |\n', ''), encoding='utf-8')
        self.cli(*args, '-o', target, ok=False)
        self.assertEqual(target.read_bytes(), original)
        matrix.write_text(matrix_text, encoding='utf-8')

        # The entries and first-use order survive each edit; an aggregate count alone misses them.
        def table_edit(document, move):
            table = document.find('.//' + W + 'tbl')
            cells = table.findall('./' + W + 'tr/' + W + 'tc')
            first, second = (cell.find(W + 'p') for cell in cells[-2:])
            last_cite = second.findall(W + 'hyperlink')[-1]
            if move:
                # Move the first citation to the preceding cell, preserving reading order.
                first_cite = second.find(W + 'hyperlink')
                second.remove(first_cite)
                first.append(first_cite)
            else:
                second.remove(last_cite)

        def swap_reference_title(document):
            token = next(t for t in document.iter(W + 't') if 'Example B' in (t.text or ''))
            token.text = token.text.replace('Example B', 'Example C')

        def move_body_citation(document):
            body = document.find(W + 'body')
            original, other = body.findall(W + 'p')[1:3]
            citation = original.find(W + 'hyperlink')
            original.remove(citation)
            other.append(citation)

        def add_layout_break(document):
            body = document.find(W + 'body')
            empty = ET.Element(W + 'p')
            ET.SubElement(ET.SubElement(empty, W + 'r'), W + 'br', {W + 'type': 'page'})
            body.insert(1, empty)

        for name, edit in [('repeat-deleted', lambda doc: table_edit(doc, False)),
                           ('wrong-cell', lambda doc: table_edit(doc, True)),
                           ('wrong-paragraph', move_body_citation),
                           ('page-break', add_layout_break),
                           ('wrong-entry', swap_reference_title)]:
            with self.subTest(name=name):
                altered = self.root / (name + '.docx')
                with ZipFile(target) as z_in, ZipFile(altered, 'w') as z_out:
                    for part in z_in.infolist():
                        data = z_in.read(part)
                        if part.filename == 'word/document.xml':
                            root = ET.fromstring(data)
                            edit(root)
                            data = ET.tostring(root, encoding='utf-8')
                        z_out.writestr(part, data)
                checked = self.cli(*args, '--check-docx', altered, ok=name == 'page-break')
                if name == 'wrong-paragraph':
                    self.assertIn('第 2 个非空段落', checked.stderr)


if __name__ == '__main__':
    unittest.main()
