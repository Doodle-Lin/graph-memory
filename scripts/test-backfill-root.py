#!/usr/bin/env python3
"""Unit tests for the project-root resolver in scripts/backfill-sessions.mjs.

The tests call the shipped resolver through the script's `--print-roots` mode, so they exercise the
real implementation instead of a copy of it. Nothing here needs the Graph Memory service, and every
fixture lives in a temporary directory that is removed afterwards.

Covered: ordinary git repository, nested/sibling git worktrees, cwd without any .git, drive root,
mixed case (path and .git marker), mixed / and \\ separators, --no-root, unresolvable gitdir
pointers, submodule-style pointers, non-ASCII directories.

Run: python -X utf8 scripts/test-backfill-root.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "backfill-sessions.mjs"
NODE = os.environ.get("GM_NODE", "node")


def resolve(paths, *flags):
    """Run the resolver for a list of cwds and return its JSON result."""
    proc = subprocess.run(
        [NODE, str(SCRIPT), "--print-roots", *flags],
        input=json.dumps(list(paths)),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise AssertionError(
            "--print-roots failed ({0})\nstdout:\n{1}\nstderr:\n{2}".format(
                proc.returncode, proc.stdout, proc.stderr
            )
        )
    return json.loads(proc.stdout)


def comparison_key(value):
    """Case- and separator-insensitive view of a path, for assertions only."""
    text = str(value).replace("/", "\\")
    while len(text) > 1 and text.endswith("\\"):
        text = text[:-1]
    return text.lower()


def ancestors(path):
    current = Path(path).resolve()
    while True:
        yield current
        if current.parent == current:
            return
        current = current.parent


def nearest_git_ancestor(path):
    """Independent precondition probe: the nearest ancestor carrying a .git entry, if any."""
    for candidate in ancestors(path):
        marker = candidate / ".git"
        if marker.exists() or marker.is_symlink():
            return candidate
    return None


def write_worktree_pointer(worktree_dir, gitdir_value):
    (Path(worktree_dir)).mkdir(parents=True, exist_ok=True)
    (Path(worktree_dir) / ".git").write_text(
        "gitdir: {0}\n".format(gitdir_value), encoding="utf-8"
    )


class ProjectRootTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if shutil.which(NODE) is None:
            raise unittest.SkipTest("node not found on PATH (set GM_NODE to override)")

        cls.tmp = Path(tempfile.mkdtemp(prefix="gm-root-test-"))

        # 1) ordinary repository: <tmp>/repo with a .git directory
        cls.repo = cls.tmp / "repo"
        (cls.repo / ".git").mkdir(parents=True)
        (cls.repo / "src" / "deep").mkdir(parents=True)

        # 2) sibling worktree, exactly like E:\workspace\ai智绘\aizhihui-upload-cleanup-20261119
        cls.sibling_worktree = cls.tmp / "repo-upload-cleanup-20261119"
        write_worktree_pointer(
            cls.sibling_worktree,
            "{}".format((cls.repo / ".git" / "worktrees" / "repo-upload-cleanup-20261119")
                        .as_posix()),
        )
        (cls.repo / ".git" / "worktrees" / "repo-upload-cleanup-20261119").mkdir(parents=True)
        (cls.sibling_worktree / "src").mkdir(parents=True)

        # 3) worktree nested inside the repository's own working tree
        cls.nested_worktree = cls.repo / "checkouts" / "wt-nested"
        write_worktree_pointer(
            cls.nested_worktree,
            "{}".format((cls.repo / ".git" / "worktrees" / "wt-nested").as_posix()),
        )
        (cls.repo / ".git" / "worktrees" / "wt-nested").mkdir(parents=True)
        (cls.nested_worktree / "pkg").mkdir(parents=True)

        # 4) plain directory tree with no .git anywhere below the drive root
        cls.plain = cls.tmp / "plain"
        (cls.plain / "sub" / "deeper").mkdir(parents=True)

        # 5) repository whose marker is spelled .GIT (case-insensitive marker lookup)
        cls.upper_marker_repo = cls.tmp / "UpperCaseRepo"
        (cls.upper_marker_repo / ".GIT").mkdir(parents=True)
        (cls.upper_marker_repo / "child").mkdir(parents=True)

        # 6) worktree whose gitdir pointer is dangling: the checkout itself must stay the project
        cls.broken_worktree = cls.tmp / "broken-worktree"
        write_worktree_pointer(
            cls.broken_worktree,
            "{}".format((cls.tmp / "gone" / ".git" / "worktrees" / "broken-worktree").as_posix()),
        )
        (cls.broken_worktree / "src").mkdir(parents=True)

        # 7) submodule-style pointer (<super>/.git/modules/<name>): the submodule stays its own project
        cls.submodule = cls.tmp / "submodule"
        write_worktree_pointer(
            cls.submodule,
            "{}".format((cls.repo / ".git" / "modules" / "submodule").as_posix()),
        )
        (cls.submodule / "lib").mkdir(parents=True)

        # 8) non-ASCII directory names, as on the real machine (E:\workspace\ai智绘\aizhihui)
        cls.cjk_repo = cls.tmp / "项目-智绘"
        (cls.cjk_repo / ".git").mkdir(parents=True)
        (cls.cjk_repo / "子目录").mkdir(parents=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def assertPath(self, actual, expected, msg=None):
        self.assertEqual(
            comparison_key(actual), comparison_key(expected),
            msg or "{0!r} does not resolve to {1!r}".format(actual, expected),
        )

    # --- ordinary repository -------------------------------------------------

    def test_repository_root_for_subdirectory(self):
        """sub/dir inside a repository belongs to the repository."""
        result = resolve([str(self.repo / "src" / "deep")])[0]
        self.assertPath(result["root"], self.repo)
        self.assertEqual(result["name"], "repo")
        self.assertEqual(result["source"], "git-dir")

    def test_repository_root_for_repository_itself(self):
        result = resolve([str(self.repo)])[0]
        self.assertPath(result["root"], self.repo)
        self.assertEqual(result["source"], "git-dir")

    def test_trailing_and_duplicate_separators(self):
        messy = str(self.repo) + "\\\\src\\\\deep\\\\"
        result = resolve([messy])[0]
        self.assertPath(result["root"], self.repo)

    # --- worktrees -----------------------------------------------------------

    def test_sibling_worktree_folds_into_owning_repository(self):
        """A worktree (.git file pointing at <repo>/.git/worktrees/<name>) is the repository."""
        result = resolve([str(self.sibling_worktree / "src")])[0]
        self.assertPath(result["root"], self.repo)
        self.assertEqual(result["name"], "repo")
        self.assertEqual(result["source"], "worktree")

    def test_nested_worktree_folds_into_owning_repository(self):
        result = resolve([str(self.nested_worktree / "pkg")])[0]
        self.assertPath(result["root"], self.repo)
        self.assertEqual(result["source"], "worktree")

    def test_worktree_and_repository_share_one_project_key(self):
        """The whole point: repository, its subdirectories and its worktrees are one project."""
        cwds = [
            str(self.repo),
            str(self.repo / "src" / "deep"),
            str(self.sibling_worktree / "src"),
            str(self.nested_worktree / "pkg"),
        ]
        results = resolve(cwds)
        keys = {item["key"] for item in results}
        self.assertEqual(len(keys), 1, "expected one project key, got {0}".format(sorted(keys)))
        self.assertPath(keys.pop(), self.repo)

    def test_unresolvable_worktree_pointer_keeps_the_checkout(self):
        result = resolve([str(self.broken_worktree / "src")])[0]
        self.assertPath(result["root"], self.broken_worktree)
        self.assertEqual(result["source"], "git-file")

    def test_submodule_pointer_keeps_the_submodule(self):
        result = resolve([str(self.submodule / "lib")])[0]
        self.assertPath(result["root"], self.submodule)
        self.assertEqual(result["source"], "git-file")

    # --- no marker, drive root ----------------------------------------------

    def test_directory_without_git_falls_back_to_itself(self):
        self.assertIsNone(
            nearest_git_ancestor(self.plain),
            "fixture precondition failed: a .git exists above {0}".format(self.plain),
        )
        result = resolve([str(self.plain / "sub" / "deeper")])[0]
        self.assertPath(result["root"], self.plain / "sub" / "deeper")
        self.assertEqual(result["source"], "no-git")

    def test_drive_root_does_not_climb_past_itself(self):
        drive = Path(self.tmp).drive + "\\"  # e.g. "C:\"
        for spelling in (drive, Path(self.tmp).drive + "/", Path(self.tmp).drive):
            result = resolve([spelling])[0]
            self.assertPath(result["root"], drive, "{0!r} -> {1!r}".format(spelling, result["root"]))
            self.assertIn(result["source"], {"no-git", "git-dir", "git-file"})

    def test_missing_drive_does_not_invent_a_parent(self):
        result = resolve(["Q:\\does-not-exist\\nested"])[0]
        self.assertPath(result["root"], "Q:\\does-not-exist\\nested")
        self.assertEqual(result["source"], "no-git")

    # --- case and separators -------------------------------------------------

    def test_mixed_case_path_resolves_to_repository(self):
        shouted = str(self.repo / "src").upper()
        result = resolve([shouted])[0]
        self.assertPath(result["root"], self.repo)
        self.assertEqual(result["source"], "git-dir")

    def test_uppercase_git_marker_is_recognised(self):
        result = resolve([str(self.upper_marker_repo / "child")])[0]
        self.assertPath(result["root"], self.upper_marker_repo)
        self.assertEqual(result["source"], "git-dir")

    def test_mixed_slash_directions_are_equivalent(self):
        forward = str(self.repo / "src" / "deep").replace("\\", "/")
        mixed = forward.replace("/src/", "\\src\\")  # E:/.../repo\src\deep
        results = resolve([str(self.repo / "src" / "deep"), forward, mixed])
        keys = {item["key"] for item in results}
        self.assertEqual(len(keys), 1, "separator style changed the project: {0}".format(sorted(keys)))
        self.assertPath(results[2]["root"], self.repo)

    def test_mixed_case_worktree_pointer_target(self):
        """The gitdir target may spell the repository differently from the cwd (real machine does)."""
        pointer_repo = self.tmp / "PointerRepo"
        (pointer_repo / ".git" / "worktrees" / "wt").mkdir(parents=True)
        worktree = self.tmp / "pointer-wt"
        write_worktree_pointer(
            worktree,
            str(pointer_repo).upper().replace("\\", "/") + "/.git/worktrees/wt",
        )
        (worktree / "src").mkdir(parents=True)
        result = resolve([str(worktree / "src")])[0]
        self.assertPath(result["root"], pointer_repo)
        self.assertEqual(result["source"], "worktree")

    # --- non-ASCII -----------------------------------------------------------

    def test_non_ascii_repository(self):
        result = resolve([str(self.cjk_repo / "子目录")])[0]
        self.assertPath(result["root"], self.cjk_repo)
        self.assertEqual(result["name"], "项目-智绘")
        self.assertEqual(result["source"], "git-dir")

    # --- --no-root -----------------------------------------------------------

    def test_no_root_restores_exact_cwd_grouping(self):
        cwds = [str(self.repo / "src" / "deep"), str(self.sibling_worktree / "src")]
        results = resolve(cwds, "--no-root")
        self.assertEqual(len(results), 2)
        for item in results:
            self.assertPath(item["root"], item["cwd"])
            self.assertEqual(item["source"], "exact-cwd")
        self.assertNotEqual(results[0]["key"], results[1]["key"])

    # --- inline argument mode ------------------------------------------------

    def test_inline_argument_mode(self):
        proc = subprocess.run(
            [NODE, str(SCRIPT), "--print-roots", str(self.repo / "src")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)[0]
        self.assertPath(result["root"], self.repo)


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    unittest.main(verbosity=2)
