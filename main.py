"""Rejected Olympic Sports, make.fun entry.

Running this module drops one fixed line -- a sport the Olympics
turned down -- into ``entry.txt`` inside the directory named by
``$MAKEFUN_OUTPUT_DIR`` (``/output`` when the variable is absent).
The line is a constant, so every run writes the same bytes.

The scorer's gate is lenient: UTF-8 text, 1 to 200 characters, not
only whitespace. The checks here are deliberately harsher, because
a line that only just passes the gate is a line that might not pass
it twice. Anything that is not a plain printable ASCII-space
one-liner is refused: control characters, C1 controls, a leading
byte-order mark, Unicode line and paragraph separators, invisible
formatting marks, every space separator other than the ordinary
space (non-breaking space included), lone surrogates, and any
leading or trailing whitespace.

The file is published atomically. The payload is first written to a
temporary file created inside the output directory itself -- never
in ``/tmp``, which may sit on a different filesystem from a
bind-mounted output directory -- then moved into place with a
rename. The staged file is verified before the rename and the
published file is verified after it; both file and directory are
fsynced, the published mode is forced to ``0644``, and staging
files left behind by a crashed earlier run are swept first.
"""

import os
import stat
import tempfile
import time
import unicodedata

REJECTED_SPORT_LINE = (
    "Synchronised Queueing: four athletes wait for the same bus, "
    "scored on patience, posture, and who cracks first."
)

FALLBACK_OUTPUT_DIR = "/output"
STAGING_PREFIX = ".entry-"
STAGING_SUFFIX = ".tmp"

# A staging file older than this can only belong to a dead run: a
# live run holds its staging file for milliseconds. The age guard
# also stops a run from ever sweeping a concurrent run's fresh file.
STALE_STAGING_AGE_SECONDS = 60.0

# General categories that may never appear in the line: Cc covers
# controls (tab and newline included) as well as C1 controls, Cf
# covers format characters such as the BOM U+FEFF and zero-width
# marks, Cs covers surrogates (unencodable as UTF-8), and Zl/Zp
# cover the U+2028/U+2029 line and paragraph separators.
BANNED_CATEGORIES = ("Cc", "Cf", "Cs", "Zl", "Zp")


def resolve_output_dir():
    """Pick the output directory, defaulting when env is blank."""
    raw = os.environ.get("MAKEFUN_OUTPUT_DIR")
    if raw is None:
        return FALLBACK_OUTPUT_DIR
    stripped = raw.strip()
    return stripped or FALLBACK_OUTPUT_DIR


def is_lone_surrogate(char):
    """True for a UTF-16 surrogate half, which UTF-8 cannot encode."""
    return 0xD800 <= ord(char) <= 0xDFFF


def find_bad_character(text):
    """Return the first unacceptable character, or None.

    Unacceptable means a banned Unicode category, a space separator
    other than the plain ASCII space, or a lone surrogate.
    """
    for char in text:
        category = unicodedata.category(char)
        if category in BANNED_CATEGORIES:
            return char
        if category == "Zs" and char != " ":
            return char
        if is_lone_surrogate(char):
            return char
    return None


def check_line_shape(text):
    """Check length, whitespace-only, and leading/trailing space."""
    if not isinstance(text, str):
        return False
    if not 1 <= len(text) <= 200:
        return False
    if not text.strip():
        return False
    return text == text.strip()


def check_line_characters(text):
    """Check that no character in the line is banned."""
    return find_bad_character(text) is None


def line_is_valid(text):
    """Full gate check: shape and characters, both must pass."""
    return check_line_shape(text) and check_line_characters(text)


def sweep_stale_staging_files(out_dir):
    """Remove staging files abandoned by a crashed earlier run.

    Only our own prefix/suffix, only older than the stale age.
    Best effort: a failure here must never block the run.
    """
    now = time.time()
    try:
        names = os.listdir(out_dir)
    except OSError:
        return 0
    swept = 0
    for name in names:
        if not name.startswith(STAGING_PREFIX):
            continue
        if not name.endswith(STAGING_SUFFIX):
            continue
        path = os.path.join(out_dir, name)
        try:
            if now - os.path.getmtime(path) < STALE_STAGING_AGE_SECONDS:
                continue
            os.unlink(path)
            swept += 1
        except OSError:
            continue
    return swept


def flush_directory(out_dir):
    """Fsync a directory so a rename inside it survives a crash."""
    fd = os.open(out_dir, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_back_and_check(path, expected):
    """Read a file back and demand exact bytes and a valid line."""
    with open(path, "rb") as handle:
        back = handle.read()
    if back != expected:
        raise SystemExit("read-back mismatch in %s" % path)
    try:
        text = back.decode("utf-8")
    except UnicodeDecodeError:
        raise SystemExit("read-back is not valid UTF-8 in %s" % path)
    if not line_is_valid(text):
        raise SystemExit("read-back fails the gate check in %s" % path)
    return text


def stage_entry(out_dir, payload):
    """Write the payload to a fresh staging file inside out_dir.

    Returns the staging path. The caller owns publishing it or
    cleaning it up.
    """
    fd, staging_path = tempfile.mkstemp(
        prefix=STAGING_PREFIX, suffix=STAGING_SUFFIX, dir=out_dir
    )
    os.chmod(staging_path, 0o644)
    with os.fdopen(fd, "wb") as handle:
        written = handle.write(payload)
        if written != len(payload):
            raise SystemExit(
                "short write: %d of %d bytes" % (written, len(payload))
            )
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(staging_path, 0o644)
    read_back_and_check(staging_path, payload)
    return staging_path


def promote_entry(staging_path, out_dir, payload):
    """Rename the staging file into place and verify the result."""
    target = os.path.join(out_dir, "entry.txt")
    os.replace(staging_path, target)
    os.chmod(target, 0o644)
    flush_directory(out_dir)
    read_back_and_check(target, payload)
    mode = stat.S_IMODE(os.stat(target).st_mode)
    if mode != 0o644:
        raise SystemExit("output mode is not 0644: %o" % mode)


def publish_line(out_dir, payload):
    """Stage the payload and publish it as entry.txt, atomically."""
    sweep_stale_staging_files(out_dir)
    staging_path = stage_entry(out_dir, payload)
    try:
        promote_entry(staging_path, out_dir, payload)
    finally:
        if os.path.exists(staging_path):
            os.unlink(staging_path)


def run():
    out_dir = resolve_output_dir()
    os.makedirs(out_dir, exist_ok=True)

    if not line_is_valid(REJECTED_SPORT_LINE):
        raise SystemExit("entry line fails the gate check")

    publish_line(out_dir, REJECTED_SPORT_LINE.encode("utf-8"))


if __name__ == "__main__":
    run()
