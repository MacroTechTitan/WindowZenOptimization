"""Text Tools (v1.7 #4). Pure text in, text out.

EVERYTHING RUNS LOCALLY. This module imports nothing that can reach a
network (tests/test_v17_04_text.py checks), and the app serves it on
127.0.0.1 only. These tools handle email lists, so nothing pasted or opened
here is sent, stored or uploaded anywhere.

Each tool reports what it could not parse instead of guessing.
"""
import csv
import io
import re

MAX_TEXT = 10 * 1024 * 1024          # 10 MB of text per call


class TextError(ValueError):
    pass


def _check(text, what="text"):
    if not isinstance(text, str):
        raise TextError(f"No {what} was given.")
    if len(text.encode("utf-8", "replace")) > MAX_TEXT:
        raise TextError("Text tools take up to 10 MB at a time.")
    return text.replace("\r\n", "\n").replace("\r", "\n")


# ═══ (a) Email text cleanup ════════════════════════════════════
_REPLY_HEADERS = (
    re.compile(r"^\s*On\b.{0,300}\bwrote:\s*$", re.I),
    re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}\s*$", re.I),
    re.compile(r"^\s*_{10,}\s*$"),                                       # Outlook's rule before a reply header
)
_HEADER_FIELD = re.compile(r"^\s*\*?(From|Sent|Date|To|Cc|Subject)\s*:\*?\s", re.I)
_FOOTERS = re.compile(r"^\s*(Sent from my \w+|Sent from Mail for Windows|Get Outlook for \w+|Sent from Outlook"
                      r"|Sent from Yahoo Mail|Sent via \w+)\b.*$", re.I)
_LIST_ITEM = re.compile(r"^\s*([-*•>]|\d+[.)]|[a-z][.)])\s")


def _reply_start(lines):
    """Index where the quoted reply chain begins, or None."""
    for i, line in enumerate(lines):
        if any(p.match(line) for p in _REPLY_HEADERS):
            return i
        # "On Tue, 1 Dec 2026, Name <a@b.c>" wrapped onto two lines, then "wrote:"
        if i + 1 < len(lines) and re.match(r"^\s*On\b", line, re.I) and re.match(r"^.{0,120}\bwrote:\s*$", lines[i + 1], re.I):
            return i
        # An Outlook header block: From: then Sent:/Date: and To:/Subject: within the next lines
        if re.match(r"^\s*\*?From\s*:", line, re.I):
            window = lines[i + 1:i + 6]
            if sum(bool(_HEADER_FIELD.match(w)) for w in window) >= 2:
                return i
    return None


def clean_email(text, strip_quotes=True, strip_signature=True, join_wrapped=True):
    text = _check(text)
    lines = text.split("\n")
    stats = {"quoted_lines": 0, "reply_chain_removed": False, "signature_removed": False,
             "footer_lines": 0, "lines_joined": 0}
    if strip_quotes:
        cut = _reply_start(lines)
        if cut is not None:
            stats["reply_chain_removed"] = True
            stats["quoted_lines"] += len(lines) - cut
            lines = lines[:cut]
        kept = []
        for line in lines:
            if line.lstrip().startswith(">"):
                stats["quoted_lines"] += 1
            else:
                kept.append(line)
        lines = kept
    if strip_signature:
        for i, line in enumerate(lines):
            if line.rstrip() in ("--", "-- ") or line == "-- ":
                stats["signature_removed"] = True
                lines = lines[:i]
                break
        kept = []
        for line in lines:
            if _FOOTERS.match(line):
                stats["footer_lines"] += 1
            else:
                kept.append(line)
        lines = kept
    lines = [line.rstrip() for line in lines]
    if join_wrapped:
        lines, stats["lines_joined"] = _join_wrapped(lines)
    out, blank = [], 0
    for line in lines:                              # collapse runs of blank lines to one
        blank = blank + 1 if not line.strip() else 0
        if blank <= 1:
            out.append(line)
    result = "\n".join(out).strip("\n")
    return {"result": result, "stats": stats}


def _join_wrapped(lines):
    """Rejoin lines a mail client hard-wrapped mid-sentence.

    A line is joined to the next when it is long (wrapped near a fixed width)
    and does not end a sentence, and the next line is ordinary text, not a
    list item or a new paragraph.
    """
    widths = [len(l) for l in lines if l.strip()]
    if not widths:
        return lines, 0
    wrap = max(widths)
    if wrap < 40:
        return lines, 0
    out, joined = [], 0
    for line in lines:
        prev = out[-1] if out else ""
        if (out and prev.strip() and line.strip() and len(prev) >= min(wrap - 15, 60)
                and not prev.rstrip().endswith((".", "!", "?", ":", ";"))
                and not _LIST_ITEM.match(line) and not _LIST_ITEM.match(prev)):
            out[-1] = prev.rstrip() + " " + line.strip()
            joined += 1
        else:
            out.append(line)
    return out, joined


# ═══ (b) CSV email-list combine ════════════════════════════════
EMAIL = re.compile(r"^[A-Za-z0-9._%+'\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")
_FIND_EMAIL = re.compile(r"[^\s<>,;\"'()\[\]]+@[^\s<>,;\"'()\[\]]+")
_ANGLE = re.compile(r'^\s*"?([^"<]*?)"?\s*<([^>]+)>\s*$')


def valid_email(addr):
    return bool(EMAIL.match(addr)) and ".." not in addr and not addr.startswith(".") and len(addr) <= 254


def _sniff(text):
    sample = text[:20000]
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return None


def _records_from_csv(text, delim):
    """(records [(email, name)], unparsed rows, note) from a delimited file."""
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
    if not rows:
        return [], 0, ""
    header = [h.strip().lower() for h in rows[0]]
    email_col = next((i for i, h in enumerate(header) if h in ("email", "e-mail", "email address", "mail",
                                                               "e-mail address")), None)
    if email_col is None:
        email_col = next((i for i, h in enumerate(header) if "mail" in h), None)
    body = rows[1:] if email_col is not None else rows
    if email_col is None:                       # no header: the column that holds addresses most often
        counts = {}
        for r in body:
            for i, cell in enumerate(r):
                if "@" in cell:
                    counts[i] = counts.get(i, 0) + 1
        if not counts:
            return [], len(body), "no column with email addresses was found"
        email_col = max(counts, key=counts.get)
        header = []
    name_cols = [i for i, h in enumerate(header) if h in ("name", "full name", "display name", "contact name")]
    first = next((i for i, h in enumerate(header) if h in ("first name", "firstname", "first", "given name")), None)
    last = next((i for i, h in enumerate(header) if h in ("last name", "lastname", "last", "surname", "family name")), None)
    records, unparsed = [], 0
    for r in body:
        cell = r[email_col].strip() if email_col < len(r) else ""
        if not cell:
            unparsed += 1
            continue
        m = _ANGLE.match(cell)
        email, name = (m.group(2).strip(), m.group(1).strip()) if m else (cell, "")
        if name_cols and name_cols[0] < len(r):
            name = r[name_cols[0]].strip() or name
        elif first is not None or last is not None:
            parts = [r[i].strip() for i in (first, last) if i is not None and i < len(r)]
            name = " ".join(p for p in parts if p) or name
        records.append((email, name))
    return records, unparsed, ""


def _records_from_list(text):
    """Plain pasted list: one address per line, or separated by commas/semicolons."""
    records, unparsed = [], 0
    for line in text.split("\n"):
        if not line.strip():
            continue
        parts = [p for p in re.split(r"[;,\t]", line) if p.strip()] if not _ANGLE.match(line) else [line]
        for part in parts:
            m = _ANGLE.match(part)
            if m:
                records.append((m.group(2).strip(), m.group(1).strip()))
                continue
            found = _FIND_EMAIL.findall(part)
            if found:
                records.extend((f.strip(".:"), "") for f in found)
            elif part.strip():
                records.append((part.strip(), ""))      # reported as invalid, not dropped silently
    return records, unparsed


def parse_source(text):
    text = _check(text).lstrip("\ufeff")
    delim = _sniff(text)
    first = text.split("\n", 1)[0]
    if delim and (delim in first) and ("@" not in first or delim in ",;\t|"):
        records, unparsed, note = _records_from_csv(text, delim)
        if records or note:
            return records, unparsed, note
    records, unparsed = _records_from_list(text)
    return records, unparsed, ""


def combine_emails(sources, keep_name=True):
    """sources: [{name, text}]. Returns the merged CSV and a summary."""
    if not isinstance(sources, list) or not sources:
        raise TextError("Add at least one list or CSV file.")
    seen, out, invalid, notes = {}, [], [], []
    total_in = dupes = unparsed = 0
    for src in sources:
        records, skipped, note = parse_source(str((src or {}).get("text", "")))
        unparsed += skipped
        if note:
            notes.append(f"{src.get('name') or 'A list'}: {note}")
        for email, name in records:
            total_in += 1
            email = email.strip().strip("<>").strip()
            if not valid_email(email):
                invalid.append(email)
                continue
            key = email.lower()
            if key in seen:
                dupes += 1
                if keep_name and name and not out[seen[key]][1]:
                    out[seen[key]][1] = name
                continue
            seen[key] = len(out)
            out.append([email, name])
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["email", "name"] if keep_name else ["email"])
    for email, name in out:
        w.writerow([email, name] if keep_name else [email])
    summary = {"total_in": total_in, "duplicates_removed": dupes, "invalid_dropped": len(invalid),
               "total_out": len(out), "rows_without_email": unparsed}
    return {"csv": buf.getvalue(), "summary": summary, "invalid": invalid[:100], "notes": notes}


# ═══ (c) Case converter ════════════════════════════════════════
CASES = ("upper", "lower", "title", "sentence")


def _title(text):
    return re.sub(r"[A-Za-z\u00C0-\u024F]+(?:'[A-Za-z\u00C0-\u024F]+)*", lambda m: m.group(0)[0].upper() + m.group(0)[1:].lower(), text)


def convert_case(text, mode):
    text = _check(text)
    if mode == "upper":
        return text.upper()
    if mode == "lower":
        return text.lower()
    if mode == "title":
        return _title(text)
    if mode == "sentence":
        low = text.lower()
        return re.sub(r"(^|[.!?]\s+|\n\s*)([a-z\u00E0-\u024F])", lambda m: m.group(1) + m.group(2).upper(), low)
    raise TextError("Choose UPPER, lower, Title or Sentence case.")


# ═══ (d) Remove duplicate lines ════════════════════════════════
def dedupe_lines(text, trim=True, ignore_case=False):
    text = _check(text)
    seen, out, removed = set(), [], 0
    for line in text.split("\n"):
        probe = line.strip() if trim else line
        if not probe.strip():
            out.append(line if not trim else "")        # blank lines are kept as they are
            continue
        key = probe.lower() if ignore_case else probe
        if key in seen:
            removed += 1
            continue
        seen.add(key)
        out.append(probe if trim else line)
    return {"result": "\n".join(out), "removed": removed, "kept": len(seen)}


# ═══ (e) Find & replace ════════════════════════════════════════
def find_replace(text, find, replace="", regex=False, ignore_case=False, apply=True):
    text = _check(text)
    if not isinstance(find, str) or find == "":
        raise TextError("Enter what to find.")
    flags = re.IGNORECASE if ignore_case else 0
    try:
        pattern = re.compile(find if regex else re.escape(find), flags | re.MULTILINE)
    except re.error as e:
        raise TextError(f"That regular expression is not valid: {e}")
    count = sum(1 for _ in pattern.finditer(text))
    if not apply:
        return {"matches": count}
    try:
        result = pattern.sub(replace if regex else (lambda _m: replace), text)
    except (re.error, IndexError) as e:
        raise TextError(f"The replacement is not valid: {e}")
    return {"matches": count, "result": result}


# ═══ (f) Column / CSV splitter ═════════════════════════════════
DELIMS = {"comma": ",", "tab": "\t", "semicolon": ";", "pipe": "|", "space": " "}


def split_columns(text, delimiter="comma", column=None, header=True):
    text = _check(text)
    delim = DELIMS.get(delimiter, delimiter)
    if not isinstance(delim, str) or len(delim) != 1 or delim in "\n\r\"":
        raise TextError("Choose a delimiter: comma, tab, semicolon, pipe, space or one other character.")
    if delim == " ":
        rows = [re.split(r" +", line.strip()) for line in text.split("\n") if line.strip()]
    else:
        try:
            rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim, strict=True) if r]
        except csv.Error as e:
            raise TextError(f"The text could not be split: {e}. Check for an unclosed quote.")
    if not rows:
        raise TextError("There is nothing to split.")
    widths = [len(r) for r in rows]
    common = max(set(widths), key=widths.count)
    ragged = [i + 1 for i, w in enumerate(widths) if w != common]
    out = {"rows": rows[:2000], "row_count": len(rows), "columns": max(widths), "ragged_rows": ragged[:100],
           "ragged_count": len(ragged), "truncated": max(0, len(rows) - 2000)}
    if column not in (None, ""):
        names = [c.strip().lower() for c in rows[0]]
        if isinstance(column, int) or str(column).isdigit():
            idx = int(column) - 1
        elif str(column).strip().lower() in names:
            idx = names.index(str(column).strip().lower())
        else:
            raise TextError(f"No column named {column!r}. Use its number (1, 2, ...) or its header.")
        if idx < 0 or idx >= max(widths):
            raise TextError(f"There is no column {int(idx) + 1}; the widest row has {max(widths)}.")
        body = rows[1:] if header else rows
        values = [r[idx] if idx < len(r) else "" for r in body]
        out["column"] = idx + 1
        out["missing"] = sum(1 for r in body if idx >= len(r))
        out["result"] = "\n".join(values)
    return out
