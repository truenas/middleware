import ast
import os

from middlewared.utils.python import get_middlewared_dir


def test_alert_source_package_imports_every_module():
    source_dir = os.path.join(get_middlewared_dir(), "alert", "source")
    with open(os.path.join(source_dir, "__init__.py")) as f:
        tree = ast.parse(f.read())

    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names}
    present = {
        filename.removesuffix(".py")
        for filename in os.listdir(source_dir)
        if filename.endswith(".py") and filename != "__init__.py"
    }

    assert present - imported == set()
