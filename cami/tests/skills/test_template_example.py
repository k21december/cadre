"""Keeps tests/skills non-empty and proves the template's generated test passes on a fresh skill."""
import subprocess
import sys

from cami import learn
from cami.reply import Reply


def test_template_skill_passes_its_own_test(tmp_path):
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "__init__.py").touch()
    src, test = learn.template("explain DCF basics", Reply(say="A DCF values a company by its future cash."), "explain_dcf_basics")
    (tmp_path / "skills" / "explain_dcf_basics.py").write_text(src)
    (tmp_path / "test_it.py").write_text(test)
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_it.py"],
                       cwd=tmp_path, capture_output=True, text=True, timeout=120,
                       env={"PYTHONPATH": f"{tmp_path}:{learn.ROOT}", "PATH": "/usr/bin:/bin"})
    assert p.returncode == 0, p.stdout
