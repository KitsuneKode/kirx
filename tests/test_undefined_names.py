"""No module uses a name that nothing defines: a function removed while one caller stays only fails when that line runs."""
import ast
import builtins
import symtable
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KNOWN = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__spec__", "__path__", "__package__", "__annotations__", "__conditional_annotations__"}


def owned(source: str, name: str = "module") -> set:
    """The names a module has at its top level."""
    top = symtable.symtable(source, name, "exec")
    out = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    scopes = top.get_children()
    while scopes:
        scope = scopes.pop()
        scopes = scopes + scope.get_children()
        out |= {s.get_name() for s in scope.get_symbols() if s.is_declared_global() and s.is_assigned()}
    return out


def missing_in_neighbours(source: str, names: dict) -> set:
    """`kittymux_x.y` for every y that module does not have."""
    tree, alias, out = ast.parse(source), {}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            alias.update({a.asname or a.name: a.name for a in node.names if a.name in names})
        elif isinstance(node, ast.ImportFrom) and node.module in names:
            out |= {f"{node.module}.{a.name}" for a in node.names if a.name not in names[node.module]}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in alias:
            module = alias[node.value.id]
            if node.attr not in names[module] and not node.attr.startswith("__"):
                out.add(f"{module}.{node.attr}")
    return out


def undefined(source: str, name: str = "module") -> set:
    top = symtable.symtable(source, name, "exec")
    scopes, used = [top], set()
    defined = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    while scopes:
        scope = scopes.pop()
        scopes += scope.get_children()
        for s in scope.get_symbols():
            if s.is_global() or scope is top:
                if s.is_assigned() or s.is_imported():
                    defined.add(s.get_name())                # `global X` inside a function
                if s.is_referenced():
                    used.add(s.get_name())
    return used - defined - KNOWN


class UndefinedNamesTests(unittest.TestCase):
    def test_the_check_sees_a_missing_function(self):
        self.assertEqual(undefined("def a():\n    return b(len('x'))\n"), {"b"})
        self.assertEqual(undefined("def a():\n    global c\n    c = 1\ndef d():\n    return c\n"), set())

    def files(self):
        return sorted([*(ROOT / "python").glob("*.py"), *(ROOT / "python/kirx_cli").glob("*.py"), ROOT / "bin" / "kittymux", ROOT / "bin" / "kirx-mcp"])

    def test_no_module_calls_what_its_neighbour_does_not_have(self):
        names = {p.stem: owned(p.read_text()) for p in (ROOT / "python").glob("kittymux_*.py")}
        for path in self.files():
            with self.subTest(path.name):
                self.assertEqual(missing_in_neighbours(path.read_text(), names), set())

    def test_no_function_is_looked_up_by_a_built_name(self):
        """`globals()[f"read_{page}"]` hides a caller from every search: a table names the functions instead."""
        for path in self.files():
            with self.subTest(path.name):
                self.assertNotRegex(path.read_text(), r"globals\(\)\[")

    def test_every_timer_calls_a_function_its_module_has(self):
        for path in self.files():
            source = path.read_text()
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("add", "stable") \
                        and isinstance(node.func.value, ast.Name) and node.func.value.id == "kittymux_timers" and len(node.args) > 1 \
                        and isinstance(node.args[1], ast.Constant) and ast.unparse(node.args[0]) == "__name__":
                    with self.subTest(path.name, timer=node.args[1].value):
                        self.assertIn(node.args[1].value, owned(source))

    def test_every_module(self):
        for path in self.files():
            with self.subTest(path.name):
                self.assertEqual(undefined(path.read_text(), path.name), set())


if __name__ == "__main__":
    unittest.main()
