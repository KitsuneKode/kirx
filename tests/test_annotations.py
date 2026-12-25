import ast
import builtins
import glob
import os
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def early_names(source: str) -> list:
    """Annotations that name something the file defines further down. Python 3.14 reads them late; every older one stops at the import."""
    tree = ast.parse(source)
    if any(isinstance(n, ast.ImportFrom) and n.module == "__future__" and any(a.name == "annotations" for a in n.names) for n in tree.body):
        return []
    later = {n.name: n.lineno for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef))}
    for n in tree.body:
        if isinstance(n, ast.Assign):
            later.update({t.id: n.lineno for t in n.targets if isinstance(t, ast.Name)})
    found = []
    outer = [n for n in tree.body] + [m for n in tree.body if isinstance(n, ast.ClassDef) for m in n.body]
    for f in outer:
        if not isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        args = f.args.posonlyargs + f.args.args + f.args.kwonlyargs + [a for a in (f.args.vararg, f.args.kwarg) if a]
        for note in [a.annotation for a in args] + [f.returns]:
            for name in (n for n in ast.walk(note) if isinstance(n, ast.Name)) if note else ():
                if later.get(name.id, 0) >= f.lineno and not hasattr(builtins, name.id):
                    found.append((f.lineno, name.id))
    return found


class AnnotationTests(unittest.TestCase):
    def test_every_file_loads_on_the_python_before_3_14(self):
        for path in sorted(glob.glob(os.path.join(ROOT, "python", "*.py")) + glob.glob(os.path.join(ROOT, "bin", "*"))):
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8", errors="replace") as f:
                source = f.read()
            if not path.endswith(".py") and "python" not in source.split("\n", 1)[0]:
                continue
            with self.subTest(os.path.basename(path)):
                self.assertEqual(early_names(source), [])

    def test_a_class_named_before_it_exists_is_found(self):
        self.assertEqual(early_names("def f(p: Later) -> int: ...\nclass Later: ...\n"), [(1, "Later")])
        self.assertEqual(early_names("from __future__ import annotations\ndef f(p: Later): ...\nclass Later: ...\n"), [])


if __name__ == "__main__":
    unittest.main()
