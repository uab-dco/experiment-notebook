#!/usr/bin/env python3
"""Release and history tools of enb (stdlib only, apart from git-filter-repo for `history`).

Same discipline as cryptoluggage's tools/release.py: the script PREPARES and VERIFIES, and PRINTS the commands that
publish (tag, push, GitHub release, twine upload); it never pushes or uploads anything. Run from the repository.

    tools/release.py check                    # is the tree releasable? (clean, version is not -dev, changelog section)
    tools/release.py build [--ref HEAD]       # sdist + wheel from a clean `git archive`, SHA256SUMS, RELEASE_NOTES.md
    tools/release.py history [--limit 300000] # trimmed-history clone, OUTSIDE the repo, plus a verification report

`history` never touches the repository: it makes a bundle backup of every ref, clones it as a mirror under
~/tmp/claude-enb-release/, removes from the whole history the blobs bigger than --limit bytes that are not in the tip
of any of --keep-refs (default dev master: the most recent versions stay available), verifies that the trees of those
refs are identical before and after, shows the sizes, and prints the commands to publish it after the owner agrees.
Binaries are never committed: releases/, dist/ and build/ are in .gitignore.
"""
import argparse
import configparser
import datetime
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile

NOT_A_RELEASE = re.compile(r"(dev|rc|a\d+|b\d+)", re.I)
WORK_ROOT = os.path.expanduser("~/tmp/claude-enb-release")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def git(*args, cwd=REPO, check=True, text=True):
    return subprocess.run(["git", "--no-optional-locks", *args], cwd=cwd, check=check, text=text,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()


def version_at(ref):
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(git("show", f"{ref}:enb/config/enb.ini"))
    return parser["enb"]["version"].strip()


def changelog_section(text, version):
    """Return the CHANGELOG.md text of the section of `version` (`# ... vX.Y.Z` or `## vX.Y.Z` heading), or None."""
    heading = re.compile(rf"^#+ .*\bv?{re.escape(version)}\b.*$", re.M)
    match = heading.search(text)
    if not match:
        return None
    following = re.compile(r"^#+ ", re.M).search(text, match.end())
    return text[match.end():following.start() if following else len(text)].strip()


def check(ref="HEAD", quiet=False):
    """Return the list of problems that stop a release of `ref`."""
    problems = []
    if git("status", "--porcelain", "--untracked-files=no"):
        problems.append("the tracked tree is dirty (commit or stash first)")
    version = version_at(ref)
    if NOT_A_RELEASE.search(version):
        problems.append(f"version {version!r} is not a release version (dev, rc, aN, bN)")
    elif changelog_section(git("show", f"{ref}:CHANGELOG.md"), version) is None:
        problems.append(f"CHANGELOG.md has no section for v{version}")
    if not quiet:
        print(f"ref {ref} ({git('rev-parse', '--short', ref)}), version {version}")
        print("\n".join(f"PROBLEM: {p}" for p in problems) or "OK: releasable")
    return problems


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(ref):
    problems = check(ref, quiet=True)
    if problems:
        sys.exit("Refusing to build:\n  " + "\n  ".join(problems))
    version = version_at(ref)
    out = os.path.join(REPO, "releases", version)
    os.makedirs(out, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="enb-release-") as tmp:
        archive = os.path.join(tmp, "src.tar")
        subprocess.run(["git", "archive", "--format=tar", f"--output={archive}", ref], cwd=REPO, check=True)
        src = os.path.join(tmp, "src")
        os.makedirs(src)
        subprocess.run(["tar", "-xf", archive, "-C", src], check=True)
        subprocess.run([sys.executable, "-m", "build", "--sdist", "--wheel", "--outdir", out, src], check=True)
    with open(os.path.join(out, "SHA256SUMS"), "w") as sums:
        for name in sorted(os.listdir(out)):
            if name.endswith((".whl", ".tar.gz")):
                sums.write(f"{sha256(os.path.join(out, name))}  {name}\n")
    notes = changelog_section(git("show", f"{ref}:CHANGELOG.md"), version)
    with open(os.path.join(out, "RELEASE_NOTES.md"), "w") as notes_file:
        notes_file.write(f"# enb v{version}\n\n{notes}\n")
    print(f"Built {out}\n\nPublish by hand, after the owner agrees (nothing was run):")
    print(f"  git tag -a v{version} -m 'enb v{version}' {ref}")
    print("  git fetch origin && git push --force-with-lease origin dev master   # only if history was rewritten")
    print(f"  git push origin v{version}")
    print(f"  gh release create v{version} releases/{version}/* --notes-file releases/{version}/RELEASE_NOTES.md")
    print(f"  python -m twine upload releases/{version}/*")


def history(limit, keep_refs):
    os.makedirs(WORK_ROOT, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    work = os.path.join(WORK_ROOT, stamp)
    os.makedirs(work)
    bundle = os.path.join(work, "before-trim.bundle")
    subprocess.run(["git", "bundle", "create", bundle, "--all"], cwd=REPO, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    mirror = os.path.join(work, "mirror")
    subprocess.run(["git", "clone", "-q", "--mirror", "--no-local", REPO, mirror], check=True)
    before = {ref: git("rev-parse", f"{ref}^{{tree}}", cwd=mirror) for ref in keep_refs}
    keep = set()
    for ref in keep_refs:
        for line in git("ls-tree", "-r", ref, cwd=mirror).splitlines():
            keep.add(line.split()[2])
    keep_file = os.path.join(work, "keep_blobs.txt")
    with open(keep_file, "w") as file:
        file.write("\n".join(sorted(keep)) + "\n")
    filter_script = os.path.join(work, "strip.py")
    with open(filter_script, "w") as file:
        file.write(STRIP_SCRIPT)
    result = subprocess.run([sys.executable, filter_script, keep_file, str(limit)], cwd=mirror, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    if result.returncode != 0:
        sys.exit(f"git-filter-repo failed (pip install git-filter-repo?):\n{result.stdout[-2000:]}")
    git("reflog", "expire", "--expire=now", "--all", cwd=mirror)
    subprocess.run(["git", "gc", "-q", "--prune=now", "--aggressive"], cwd=mirror, check=True)
    after = {ref: git("rev-parse", f"{ref}^{{tree}}", cwd=mirror) for ref in keep_refs}
    original_size = [l for l in git("count-objects", "-vH", cwd=REPO).splitlines() if "size-pack" in l]
    print(f"Backup bundle (all refs):  {bundle}\nTrimmed mirror:            {mirror}")
    print(f"Pack size before (repo): {original_size}   after: "
          f"{[l for l in git('count-objects', '-vH', cwd=mirror).splitlines() if 'size-pack' in l]}")
    for ref in keep_refs:
        print(f"tip tree of {ref}: {'IDENTICAL' if before[ref] == after[ref] else 'DIFFERENT (stop!)'}")
    if any(before[r] != after[r] for r in keep_refs):
        sys.exit(1)
    print("\nNothing was changed in the repository. To publish, after the owner agrees (run them by hand):")
    print(f"  cd {mirror}")
    print("  git remote add origin ssh://git@github.com/uab-dco/experiment-notebook.git")
    print("  git push --force-with-lease origin dev master   # and each tag, forced one by one")
    print("Then re-clone the working copy from the trimmed repository (hashes changed: old worktrees and branches "
          "do not match any more; keep the bundle until everything is verified).")


STRIP_SCRIPT = '''import sys
import git_filter_repo as fr
keep = {line.strip() for line in open(sys.argv[1]) if line.strip()}
limit = int(sys.argv[2])
def blob_callback(blob, metadata):
    if len(blob.data) > limit and blob.original_id.decode() not in keep:
        blob.skip()
fr.RepoFilter(fr.FilteringOptions.parse_args(["--force", "--quiet"]), blob_callback=blob_callback).run()
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check").add_argument("--ref", default="HEAD")
    build_parser = sub.add_parser("build")
    build_parser.add_argument("--ref", default="HEAD")
    history_parser = sub.add_parser("history")
    history_parser.add_argument("--limit", type=int, default=300000, help="bytes (default 300000)")
    history_parser.add_argument("--keep-refs", nargs="+", default=["dev", "master"])
    args = parser.parse_args()
    if args.command == "check":
        sys.exit(1 if check(args.ref) else 0)
    elif args.command == "build":
        build(args.ref)
    else:
        history(args.limit, args.keep_refs)


if __name__ == "__main__":
    main()
