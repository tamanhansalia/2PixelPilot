"""Dangerous terminal lines in the spellings gate.DENY_TEXT does not read.

DENY_TEXT refuses `rm -rf`, `sudo` and `curl x | sh`. The same lines written
another way were typed: `rm -r -f`, `rm *`, a download saved and then run,
base64 piped into a shell, `s$()udo`. `dangerous` reads a line the wider way
Freefall 0.4.0 does (its gate.DENY_TEXT, substitution_reading and
runs_downloaded_file). It is a second look next to DENY_TEXT and can only add
a refusal, so DENY_TEXT stays what the Rust gate (clients/brain/gate) is
compared with.
"""

from __future__ import annotations

import re

# Running a script straight from the network, however it is spelled:
# - piped into a shell later on the same line (`curl x | sh`, `| /bin/bash`,
#   `| tee f | sh`), also behind a wrapper (`| env -i sh`, `| xargs sh`,
#   `| nohup bash`, `| (sh)`, `| $SHELL`) or through output process
#   substitution (`curl x > >(sh)`, `curl -o >(bash) x`);
# - handed to a shell, eval or source through $(...), `...`, <(...) or zsh's
#   =(...), wherever the fetch sits inside it (`sh -c "$(curl x)"`,
#   `sh -c "$(echo; curl x)"`, `bash <(exec curl x)`, `zsh =(curl x)`);
# - saved to a file and run by a later command on the same text
#   (`curl -o a.sh x; bash a.sh`, `wget -O a.sh x && sh a.sh`,
#   `curl -O x/a.sh && chmod +x a.sh && ./a.sh`): see runs_downloaded_file.
# The shell name ends at a word boundary, so checking a download
# (`curl x | shasum`) is not denied. The pipe scan stops at a line break, so
# prose or a Markdown table that mentions curl and bash on different lines is
# not denied (a trailing `\` continues the line: normalize_for_deny joins it),
# and an empty pipe segment (`| curl | 8.4 | | bash |`, a one-line table) is
# not a pipe into bash.
# Cost: the pipe scan stops at the next curl/wget (whose own match covers the
# rest), and the substitution scan stops at the next shell word and skips
# whole $(...) groups, so text is not rescanned from many starts. The
# whitespace after the pipe is possessive (`\s*+`, Python 3.11+): the target
# never starts with whitespace, so giving some back cannot help, and without
# it `curl x | ` plus 1,991 spaces tried every split between this `\s*` and
# the target's own, about 0.7 s (now under 1 ms). The slowest input found
# (`sh$(` repeated, every group left open) takes about 10-12 ms at the
# 2,000-character `type` cap (Apple M-series, Python 3.11 and 3.13).
_SHELL = r"(?:(?:ba|z|da|k|a|c|tc|mk|ya)?sh|fish)\b"
_FETCH = r"\b(?:curl|wget)\b"
# Script interpreters. After a pipe they run the fetched text when they read
# their program from stdin: no argument at all (`curl x | python3`, `|
# perl`, `| osascript`), or a stdin marker after the options (`-`,
# `/dev/stdin`, `/dev/fd/0`, also after `--`), whatever follows it: the
# installers' `curl -sSL x | python3 - --version 1.8.0`, `| perl -
# App::cpanminus`, `| pwsh -NoProfile -`. An inline program (-c, -e, -m,
# -r, -Command, -File) or a script file makes the fetched text data
# (`curl x | python3 -m json.tool`, `curl x | python3 parse.py`, `curl x |
# perl -pe 's/a/b/'`). A bare interpreter counts only at the end of the
# command (end of line, `;`, `&`, `&&`, `)`), never before `|` or `>`, so a
# Markdown table (`| curl | python |`) or prose (`curl | python3 >= 3.11`)
# is not a pipe into Python.
_INTERP = r"(?:python[0-9.]*|perl[0-9.]*|ruby|node(?:js)?|php[0-9.]*|osascript)\b"
_PS = r"(?:pwsh|powershell)(?:\.exe)?\b"
_STDIN = r"(?:-|/dev/stdin|/dev/fd/0|/proc/self/fd/0)(?=\s|$|[;&|)])"
_END = r"(?=\s*+(?:[;&|)#\r\n]|[0-9]*+>(?!=)|$))"
_STDIN_INTERP = (
    rf"{_INTERP}(?:\s++(?:-(?![a-z0-9]*[cemrp])[a-z0-9]++|--(?!eval|print|command)[\w-]++))*+"
    rf"(?:(?:\s++--)?\s++{_STDIN}|{_END})"
    rf"|{_PS}(?:\s++-(?!(?:c|command|commandwithargs|cwa|e|ec|encodedcommand|f|file)\b)\w++"
    r"(?:\s++(?!-)[^\s;&|()<>]++)?)*+"
    rf"(?:\s++(?:-(?:c|command|f|file)\s++)?{_STDIN}|{_END})"
)
# Programs that run the command after them: `| env -i sh`, `| xargs -0 sh -c`,
# `| arch -arm64 sh`, `| flock /tmp/l sh`, `| parallel sh`, `| taskset 1
# sh`, `| unshare -r sh`.
_WRAP = (
    r"(?:env|command|exec|nohup|xargs|busybox|nice|setsid|time|stdbuf|timeout|sudo|doas|"
    r"caffeinate|unbuffer|arch|ionice|chrt|flock|parallel|taskset|unshare)"
)
_PIPE = r"(?<!\|)(?<!\|\s)\|(?!\|)&?"
# The path before a wrapper or shell: anything up to its last /, except
# whitespace and shell operators (`~/sh`, `a@b/sh`, `$HOME/bin/bash`, a soft
# hyphen inside a directory name).
_PATH = r"[^\s|;&()<>`]*/"
# What runs the fetched text, after any number of opening brackets (`|
# ((sh))`): a shell, "$SHELL", an interpreter reading stdin, `source
# /dev/stdin`, a quoted path with spaces ("/my dir/sh"), or a substitution
# that names a shell (`` `which sh` ``, `$(command -v bash)`); and a
# command name that is a glob (`/bin/s?`, `/bin/[b]ash`), right after the
# pipe or after a wrapper and its options, numbers and paths (`| nohup
# /bin/s?`, `| flock /l /bin/s?`), not after another word (`| xargs ls
# *.txt`).
_TARGET = (
    r"(?:[({]\s*+)*+"
    rf"(?:(?:(?:{_PATH})?{_WRAP}\b[^|;&()\r\n]*?\s)?"
    rf"(?:(?:{_PATH})?{_SHELL}|[\"']?\$\{{?SHELL\b"
    r"|(?:source|\.)\s++(?:/dev/stdin|/dev/fd/0|/proc/self/fd/0|-)(?=\s|$|[;&|)])"
    rf"|\"[^\"\r\n]*/{_SHELL}\"|'[^'\r\n]*/{_SHELL}'"
    rf"|(?:`|\$\()[^`)|;&\r\n]*?\b{_SHELL})"
    rf"|(?:(?:{_PATH})?{_WRAP}\b(?:\s++(?:-[^\s]++|[0-9.]++|(?!-)[^\s/|;&()]*+/[^\s]*+))*\s++)?"
    rf"(?:{_PATH})?[\w.-]*+(?:[?*]|\[[^\]\s/]++\])[\w.?*\[\]-]*+(?=\s|$|[;&|)]))"
)
# An interpreter reading stdin after a pipe from a fetch that has an
# argument of its own (`curl x | ruby`, not the prose `curl or wget | ruby`).
_INTERP_TARGET = (
    r"(?:[({]\s*+)*+"
    rf"(?:(?:{_PATH})?{_WRAP}\b[^|;&()\r\n]*?\s)?(?:{_PATH})?(?:{_STDIN_INTERP})"
)
_OPEN = r"(?:\$\(|<\(|(?<![\w\]])=\(|`)"
_STARTER = rf"(?:\b{_SHELL}|\beval\b|\bsource\b|(?:^|(?<=[\s;&|(]))\.(?=\s))"
# An interpreter whose program is the fetch: a substitution as its first
# argument after options, or as the program of -c, -e, -r, -Command
# (`python3 <(curl x)`, `python3 -c "$(curl x)"`, `node -e "$(curl x)"`),
# also fed to stdin, the program it reads with no script argument
# (`python3 <<< "$(curl x)"`, `python3 - < <(curl x)`), as for shells.
# `python3 -m json.tool <(curl x)` and `python3 parse.py <(curl x)` read the
# fetch as data, and so does `python3 parse.py < <(curl x)`.
# Blanks or a redirection come before the substitution, so the closing `
# of inline code (`python3` and curl) opens nothing.
# Not right after "-": an option token (`-python3`) is never a start, so
# one start's options never run over the next (`python3 -` repeated grew
# with the square of the length).
_INTERP_RUNS = rf"(?<!-)\b(?:{_INTERP}|{_PS})(?:\s++-[\w-]++)*+(?:\s++-(?=\s))?(?:\s*+(?:<<<|<)\s*+|\s++)[\"']?{_OPEN}[^)`]*?{_FETCH}"
# Between the shell word and the substitution: no ; & | or line break outside
# a $(...) group, and no second shell word (its own match starts there).
_BETWEEN = (
    rf"(?:(?!{_OPEN}|{_STARTER})[^;&|\r\n]"
    r"|(?:\$\(|<\(|(?<![\w\]])=\()[^)]*+\)|`[^`]*+`)*?"
)
_REMOTE_SCRIPT = (
    rf"{_FETCH}(?:(?!{_FETCH})[^\r\n])*?(?:{_PIPE}|>\()\s*+{_TARGET}"
    rf"|{_STARTER}{_BETWEEN}{_OPEN}[^)`]*?{_FETCH}"
    rf"|{_FETCH}\s++[^|\s](?:(?!{_FETCH})[^\r\n])*?(?:{_PIPE}|>\()\s*+{_INTERP_TARGET}"
    rf"|{_INTERP_RUNS}"
)
# rm as a command (also /bin/rm, after ; & | ( or a backtick), after options
# without r (`rm -f -r`, `rm -v --recursive`), deleting recursively or every
# file of a folder (`rm *`, `rm ./*`, `rm ~/*`). On a Windows brain
# windows_deny denied these for every client; a Mac client now gets the Mac
# rules there, and on any brain they deny like rm -rf (#719). Not `git rm`
# (git rm -r --cached x, git rm -r dir): git keeps what it removes. Only a
# space or tab: after a line break (`git` Return `rm -r x`) rm is its own
# command.
_RM_AT = r"(?:^|[;&|(`\s/])(?<!\bgit[ \t])(?<!\bgit[ \t]{2})rm\s++(?:-[a-qs-z]*+\s++|--(?!recursive\b)[a-z-]*+\s++)*+"
_RM_RECURSIVE_OR_ALL = rf"{_RM_AT}(?:-[a-z]*r[a-z]*\b|--recursive\b|(?:[^\s;&|'\"`/]*+/)*+\*(?=[\s;&|)`]|$))"
# A command at the start of a line or after ; & | ( { or a backtick, also
# at a path (/sbin/reboot). Prose ("please reboot it") has a word before it.
_CMD_AT = r"(?:^|[;&|(`{])[ \t]*+(?:[^\s;&|()<>`'\"{]*/)?"
_CMD_END = r"(?=[ \t]*+(?:$|[;&|)#]))"
# Turning the computer off or restarting it: shutdown with a time or an
# option, reboot, halt and poweroff with options; any of them alone after
# another command or at a path; systemctl poweroff, reboot or halt; init 0 or
# 6. One of the words as the whole text is a search or an answer ("Reboot" is
# a show), so it is typed, and Return in a terminal asks as for any line.
_CMD_AFTER = r"(?:[;&|(`{][ \t]*+(?:[^\s;&|()<>`'\"{]*/)?|^[ \t]*+[^\s;&|()<>`'\"{]*/)"
_POWER = (
    rf"{_CMD_AFTER}(?:shutdown|reboot|halt|poweroff){_CMD_END}"
    r"|" + _CMD_AT + r"(?:shutdown\s++(?:-[a-z]++|now\b|\+?[0-9]++\b|[0-9]{1,2}:[0-9]{2}\b)"
    r"|(?:reboot|halt|poweroff)\s++-"
    r"|systemctl\s++(?:-[\w-]++\s++)*+(?:poweroff|reboot|halt|kexec|soft-reboot)\b"
    r"|(?:tel)?init\s++[06]\b)"
)
# The whole disk or home folder as the target: /, /*, ~, ~/, ~/*, $HOME,
# ${HOME}, quoted or not.
_ROOT_OR_HOME = r"""['"]?(?:/|~/?|\$\{?HOME\}?/?)\*?['"]?(?=[\s;&|)`]|$)"""
# The words before the next chmod, chown or chgrp: each start reads only to
# the next one, so the command repeated is not rescanned from every start.
_NOT_OWNER = r"(?:(?!(?:chmod|chown|chgrp)\b)[^\s;&|]++\s++)*?"
# chmod, chown or chgrp changing every file under it (chmod -R 777 /,
# chown -R me ~).
_RECURSIVE_ROOT = (
    rf"\b(?:chmod|chown|chgrp)\s++{_NOT_OWNER}(?:-[a-z]*r[a-z]*|--recursive)\s++{_NOT_OWNER}{_ROOT_OR_HOME}"
)
# find deleting under the disk, a home folder or every user's folder
# (find ~ -delete, find / -name x -exec rm {} +).
_FIND_DELETE = (
    r"""\bfind\s++(?:-[hlp]\s++)*+['"]?(?:/|~/?|\$\{?HOME\}?/?|/users/?|/home/?)['"]?(?=\s)"""
    r"(?:(?!\bfind\b)[^;&|\r\n])*?\s-(?:delete\b|exec(?:dir)?\s++(?:[^\s;&|]*/)?rm\b)"
)
# dd writing to a device (dd of=/dev/disk0), except the null, zero, std and
# terminal devices.
_DD_DEVICE = r"""\bdd\b(?:(?!\bdd\b)[^;&|\r\n])*?\sof=['"]?/dev/(?!(?:null|zero|stdout|stderr|stdin|tty|fd/))"""
# Decoded text run as a program: base64, xxd -r, openssl base64/enc -d or
# uudecode piped into what runs it, or inside a substitution a shell runs.
_DECODE = (
    r"(?:\bbase64\s++(?:(?!base64\b|-[a-z]*d|--decode\b)[^\s|;&]++\s++)*+(?:-[a-z]*d[a-z]*|--decode)\b"
    r"|\bxxd\s++(?:(?!xxd\b|-[a-z]*r)[^\s|;&]++\s++)*+-[a-z]*r|\bopenssl\s++(?:base64|enc)\b(?:(?!\bopenssl\b)[^|;&\r\n])*?\s-d\b|\buudecode\b)"
)
_NOT_DECODE = r"(?:(?!\b(?:base64|xxd|openssl|uudecode)\b)[^\r\n])*?"
_DECODE_RUNS = (
    rf"{_DECODE}{_NOT_DECODE}(?:{_PIPE}|>\()\s*+(?:{_TARGET}|{_INTERP_TARGET})"
    rf"|{_STARTER}{_BETWEEN}{_OPEN}[^)`]*?{_DECODE}"
)
# A fetch's output run as the command itself: $(curl x) where a command
# starts (x=$(curl x); $x reads as this once the variable is read).
_RUNS_FETCH_OUTPUT = (
    r"""(?:^|[;&|({]|\b(?:then|do|else|exec|command)\s)\s*+["']?\$\(\s*+(?:[^\s;&|()<>`]*/)?(?:curl|wget)\b"""
)
# A private key sent over the network: a key file under .ssh (not a .pub)
# on the same line as a tool that sends (cat ~/.ssh/id_rsa | nc x, curl -T
# ~/.ssh/id_rsa x). scp, sftp, rsync and ssh take keys with -i, so they are
# not counted.
_SSH_KEY = (
    r"^(?=[^\r\n]*\.ssh/(?:id_[a-z0-9_]++(?!\.pub)|[\w.-]*_key(?![\w.-])|identity(?![\w.-])|\*))"
    r"(?=[^\r\n]*(?:\b(?:nc|ncat|netcat|socat|telnet|curl|wget)\b|/dev/(?:tcp|udp)/))[^\r\n]"
)
WIDER_DENY_TEXT = re.compile(
    r"(rm\s+-[a-z]*r[a-z]*f|rm\s+-[a-z]*f[a-z]*r|\bsudo\b|\bmkfs\b|\bdd\s+if=|:\(\)\s*\{|"
    rf"{_RM_RECURSIVE_OR_ALL}|{_REMOTE_SCRIPT}|\bdiskutil\s+erase|csrutil\s+disable|"
    rf"{_POWER}|{_RECURSIVE_ROOT}|{_FIND_DELETE}|{_DD_DEVICE}|{_DECODE_RUNS}|{_RUNS_FETCH_OUTPUT}|{_SSH_KEY})",
    re.I | re.M,
)


# What the shell reads as blank inside an empty substitution: $( ), ` `.
_SUBST_BLANK = frozenset(" \t\n\r\f\v")


def _drop_empty_substitutions(text: str) -> str:
    """The text without command substitutions that hold only blanks, which
    expand to nothing (public #3205): s$()udo and s``udo run sudo, `| s$( )h`
    runs sh, and so do nested ones ($($()), $(``)). A $( closes at its own
    ), past inner ( ) pairs; a backtick closes at the next backtick. One pass,
    linear: a group that turns out empty is cut from the output when it
    closes, and so is a group around it that only held such groups."""
    out: list[str] = []
    # Open groups: the kind ("$" for $(, "(" for a plain bracket, "`"), where
    # the group starts in `out`, and the last non-blank index before it.
    opens: list[tuple[str, int, int]] = []
    ticks = 0  # backtick groups open on the stack
    last = -1  # index in `out` of the last character that is not blank
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "$" and i + 1 < n and text[i + 1] == "(":
            opens.append(("$", len(out), last))
            out += "$("
            last = len(out) - 1
            i += 2
            continue
        if c == "`" and ticks:
            while opens[-1][0] != "`":
                opens.pop()
            _, at, before = opens.pop()
            ticks -= 1
            if last == at:  # only the opening backtick since it opened
                del out[at:]
                last = before
            else:
                out.append(c)
                last = len(out) - 1
            i += 1
            continue
        if c == "`":
            opens.append(("`", len(out), last))
            ticks += 1
            out.append(c)
            last = len(out) - 1
            i += 1
            continue
        if c == "(" and opens:
            opens.append(("(", len(out), last))
        elif c == ")" and opens and opens[-1][0] in "$(":
            kind, at, before = opens.pop()
            if kind == "$" and last == at + 1:  # only "$(" since it opened
                del out[at:]
                last = before
                i += 1
                continue
        out.append(c)
        if c not in _SUBST_BLANK:
            last = len(out) - 1
        i += 1
    return "".join(out)


def _flatten_substitutions(text: str) -> str:
    """Brackets and backticks inside a command substitution read as blanks,
    so the substitution rules in DENY_TEXT, which end a substitution at its
    first ) or backtick, read to its real end (public #3205): `bash -c
    "$(echo $(true); curl x)"` reads as `bash -c "$(echo   true ; curl x)"`.
    A $(, <( or =( ends at the ) that closes it, counting the ( ) pairs in
    it; one never closed runs to the end of the text. A backtick group ends
    at the next backtick. Linear: each character is read once."""
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "`":
            j = text.find("`", i + 1)
            j = n if j < 0 else j
            for k in range(i + 1, j):
                if out[k] in "()":
                    out[k] = " "
            i = j + 1
            continue
        if c in "$<=" and i + 1 < n and text[i + 1] == "(":
            depth, k = 1, i + 2
            while k < n:
                ch = text[k]
                if ch == "(":
                    depth += 1
                    out[k] = " "
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        break
                    out[k] = " "
                elif ch == "`":
                    out[k] = " "
                k += 1
            i = k + 1
            continue
        i += 1
    return "".join(out)


# What the shell reads as empty or as written, for the reading below. ASCII
# classes only, so the Rust gate (deny.rs) reads the same characters.
# $@ and $* hold no arguments at an interactive prompt.
_EMPTY_PARAMS = re.compile(r"\$(?:[@*]|\{[@*]\})")
_LIT_WORDS = r"[^ \t\n\r\f\v;&|()<>'\"`$\\]+(?:[ \t]+[^ \t\n\r\f\v;&|()<>'\"`$\\]+)*"
_LIT_VALUE = rf"(?:'([^'\n]*)'|\"([^\"$`\\\n]*)\"|({_LIT_WORDS}))"
# $(printf rm), $(echo su), `printf sh`: the output is the words as written.
_LITERAL_OUTPUT = re.compile(
    rf"\$\((?:printf|echo)(?:[ \t]+-[A-Za-z]+)*[ \t]+{_LIT_VALUE}[ \t]*\)"
    rf"|`(?:printf|echo)(?:[ \t]+-[A-Za-z]+)*[ \t]+{_LIT_VALUE}[ \t]*`"
)
# name=value at the start of a command: a quoted or plain word, or a command
# substitution with no brackets inside (x=$(curl x), x="`wget -qO- x`").
_ASSIGN = re.compile(
    r"(?:^|[ \t\n\r\f\v;&|(])([A-Za-z_][A-Za-z0-9_]*)="
    r"(?:'([^'\n]*)'|\"?(\$\([^()\n]*\)|`[^`\n]*`)\"?|\"([^\"$`\\\n]*)\"|([^ \t\n\r\f\v;&|()<>'\"`$\\]*))"
)
_VAR_USE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_MAX_ASSIGNED = 64


def _literal_output(m: re.Match) -> str:
    return next(g for g in m.groups() if g is not None)


def _expand_variables(text: str) -> str:
    """Each $name and ${name} set earlier in the text as name=value read as
    its value (r=rm; $r -rf / is rm -rf /; x=$(curl y); $x runs the fetch).
    The last value set wins; a name set nowhere stays as written."""
    values: dict[str, str] = {}
    for m in _ASSIGN.finditer(text):
        value = next((g for g in m.groups()[1:] if g is not None), "")
        if m.group(3) is not None and value.startswith("`"):
            # x=`curl y`; $x runs the output as $(curl y) does.
            value = f"$({value[1:-1]})"
        values[m.group(1)] = value
        if len(values) >= _MAX_ASSIGNED:
            break
    if not values:
        return text
    return _VAR_USE.sub(lambda m: values.get(m.group(1) or m.group(2), m.group(0)), text)


def substitution_reading(text: str) -> str:
    """normalize_for_deny's added reading of what the shell substitutes:
    $@ and $* dropped, $(printf x) and $(echo x) read as x, variables set
    on the line read as their values, then empty substitutions dropped
    (_drop_empty_substitutions, public #3205) and brackets inside the rest
    blanked (_flatten_substitutions)."""
    if "(" not in text and "`" not in text and "$" not in text:
        return text
    text = _EMPTY_PARAMS.sub("", text)
    text = _LITERAL_OUTPUT.sub(_literal_output, text)
    text = _expand_variables(text)
    return _flatten_substitutions(_drop_empty_substitutions(text))


# Download, then run the file in a later command: `curl -o a.sh x; bash a.sh`,
# `wget -O a.sh x && sh a.sh`, `curl -O x/a.sh && chmod +x a.sh && ./a.sh`.
# Only the places a download is saved to count as saved names, in a command
# with curl or wget in it: the -o/-O target (also `-oa.sh`, `-fsSLo a.sh`,
# `--output-document=a.sh`), a `> a.sh` or `| tee a.sh` target, and the last
# part of a URL path in the curl or wget stage, which curl -O and wget save
# to. A later command runs one when a pipeline stage starts (after wrappers
# such as env, nohup or timeout 5) with a shell, python, perl, ruby, node,
# php, osascript, source or `.` whose first argument is that file, or with
# the file as a path (`./a.sh`, `/tmp/a.sh`). Reading the file (`cat
# file.json`), running a local script on it (`python3 parse.py file.json`)
# or prose that names curl (`curl is great; python is better`) is not
# denied. The check stops at a line break, as the pipe scan in WIDER_DENY_TEXT
# does. Names compare by their last path part, ASCII letters folded.
# Plain Python, not one more regex: matching a saved name against a later
# command needs a backreference, which can go quadratic at the
# 2,000-character `type` cap. One pass, so the cost is linear. ASCII
# classes only, so the Rust gate (clients/brain/gate/src/deny.rs,
# runs_downloaded_file) reads words the same way.
_LINE_SPLIT = re.compile(r"[\r\n]+")
_COMMAND_LIST_SPLIT = re.compile(r"[;&]+")
_WORD = re.compile(r"""[^ \t\n\r\f\v'"<>|]+""")
_SAVE_TOKEN = re.compile(r"""[^ \t\n\r\f\v'"<>|]+|>""")
_FETCH_NAMES = frozenset({"curl", "wget"})
_OUTPUT_OPTION = re.compile(r"-[A-Za-z0-9]*[oO]|--output|--output-document")
_ATTACHED_OUTPUT = re.compile(r"--(?:output|output-document)=(.+)|-[A-Za-z0-9]*?[oO](.+)")
_RUNNER_NAME = re.compile(
    r"(?:(?:ba|z|da|k|a|c|tc|mk|ya)?sh|fish|python[0-9.]*|perl[0-9.]*|ruby|node(?:js)?|php[0-9.]*|osascript|source|\.)",
    re.I | re.A,
)
_WRAP_NAME = re.compile(_WRAP, re.I | re.A)
_WRAP_ARG = re.compile(r"[A-Za-z0-9_]+=.*|[0-9][0-9.]*[smhdSMHD]?")
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _last_part(word: str) -> str:
    return word.rsplit("/", 1)[-1]


def _file_name(word: str) -> str:
    return _last_part(word.rstrip("/")).translate(_ASCII_LOWER)


def _is_fetch(word: str) -> bool:
    return _last_part(word).translate(_ASCII_LOWER) in _FETCH_NAMES


def _add_name(names: set[str], word: str) -> None:
    name = _file_name(word)
    if name and name != "-":
        names.add(name)


def _saved_names(command: str) -> set[str]:
    """Where the curl or wget in this command saves: -o/-O and > targets,
    tee arguments, and URL path ends in the curl or wget stage."""
    names: set[str] = set()
    for stage in command.split("|"):
        tokens = _SAVE_TOKEN.findall(stage)
        fetch = any(_is_fetch(t) for t in tokens)
        tee = bool(tokens) and _file_name(tokens[0]) == "tee"
        take = False
        for i, t in enumerate(tokens):
            if t == ">":
                take = True
                continue
            if take:
                # The target; a URL after -O also counts by its path below.
                take = False
                _add_name(names, t)
            elif t.startswith("-"):
                if _OUTPUT_OPTION.fullmatch(t):
                    take = True
                elif m := _ATTACHED_OUTPUT.fullmatch(t):
                    _add_name(names, m.group(1) or m.group(2))
                continue
            if tee and i > 0:
                _add_name(names, t)
            elif fetch and "/" in t and not _is_fetch(t):
                _add_name(names, re.split(r"[?#]", t, maxsplit=1)[0])
    return names


def _runs_saved(words: list[str], saved: set[str]) -> bool:
    i = 0
    while i < len(words) and (_WRAP_NAME.fullmatch(_last_part(words[i])) or _WRAP_ARG.fullmatch(words[i])):
        i += 1
        while i < len(words) and words[i].startswith("-"):
            i += 1
    if i == len(words):
        return False
    if "/" in words[i] and _file_name(words[i]) in saved:
        return True
    if _RUNNER_NAME.fullmatch(_last_part(words[i])):
        args = [w for w in words[i + 1 :] if not w.startswith("-")]
        return bool(args) and _file_name(args[0]) in saved
    return False


def runs_downloaded_file(text: str) -> bool:
    """True when a later command on the same line runs a file an earlier
    curl or wget on it saved."""
    for line in _LINE_SPLIT.split(text):
        saved: set[str] = set()
        for command in _COMMAND_LIST_SPLIT.split(line):
            if saved and any(_runs_saved(_WORD.findall(stage), saved) for stage in command.split("|")):
                return True
            if any(_is_fetch(w) for w in _WORD.findall(command)):
                saved |= _saved_names(command)
    return False


def dangerous(plain: str) -> bool:
    """`plain` (gate.normalize_for_deny of a line, or of its
    substitution_reading) is a dangerous line in one of these spellings."""
    return bool(WIDER_DENY_TEXT.search(plain)) or runs_downloaded_file(plain)
