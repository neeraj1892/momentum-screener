"""Import sources — every source yields the same shape:
list of worksheets, each {"name": str, "rows": list[list[str]]}.

New sources (REST APIs, clipboard, broker exports) implement fetch() and
the rest of the pipeline is reused unchanged.
"""
from __future__ import annotations

import csv
import io
import json
import re
from abc import ABC, abstractmethod
from pathlib import Path


class ImportSource(ABC):
    name: str = "base"

    @abstractmethod
    def fetch(self) -> list[dict]:
        """Return [{"name": worksheet, "rows": [[cell, ...], ...]}, ...]."""


def _rows_from_xlsx_bytes(data: bytes) -> list[dict]:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True,
                                data_only=True)
    out = []
    for ws in wb.worksheets:
        rows = [["" if c is None else str(c).strip() for c in row]
                for row in ws.iter_rows(values_only=True)]
        rows = [r for r in rows if any(x for x in r)]
        if rows:
            out.append({"name": ws.title, "rows": rows})
    return out


def _rows_from_csv_text(text: str, name: str = "Sheet1") -> list[dict]:
    rows = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text))]
    rows = [r for r in rows if any(x for x in r)]
    return [{"name": name, "rows": rows}] if rows else []


class GoogleSheetsSource(ImportSource):
    """Public/shareable Google Sheets link.

    Downloads the XLSX export (all worksheets) with a CSV-export fallback.
    `fetcher(url) -> (content_bytes, content_type)` is injectable so the
    pipeline is testable without network access.
    """
    name = "google_sheets"

    _ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9_-]+)")
    _GID_RE = re.compile(r"[#&?]gid=(\d+)")

    def __init__(self, url: str, fetcher=None):
        self.url = url
        self.fetcher = fetcher or self._http_fetch

    @classmethod
    def sheet_id(cls, url: str) -> str:
        m = cls._ID_RE.search(url)
        if not m:
            raise ValueError("Not a Google Sheets link (no /spreadsheets/d/<id>)")
        return m.group(1)

    @classmethod
    def export_urls(cls, url: str) -> list[str]:
        sid = cls.sheet_id(url)
        base = f"https://docs.google.com/spreadsheets/d/{sid}/export"
        urls = [f"{base}?format=xlsx"]
        gid = cls._GID_RE.search(url)
        urls.append(f"{base}?format=csv" + (f"&gid={gid.group(1)}" if gid else ""))
        return urls

    @staticmethod
    def _http_fetch(url: str):
        import requests
        resp = requests.get(url, timeout=30, allow_redirects=True)
        resp.raise_for_status()
        return resp.content, resp.headers.get("content-type", "")

    def fetch(self) -> list[dict]:
        errors = []
        for export_url in self.export_urls(self.url):
            try:
                content, ctype = self.fetcher(export_url)
            except Exception as exc:
                errors.append(f"{export_url}: {exc}")
                continue
            if b"<html" in content[:200].lower():
                errors.append(f"{export_url}: got an HTML page — is the sheet "
                              "shared as 'Anyone with the link can view'?")
                continue
            if "spreadsheetml" in ctype or export_url.endswith("xlsx") \
               and content[:2] == b"PK":
                try:
                    sheets = _rows_from_xlsx_bytes(content)
                    if sheets:
                        return sheets
                except Exception as exc:
                    errors.append(f"xlsx parse: {exc}")
                    continue
            try:
                sheets = _rows_from_csv_text(content.decode("utf-8-sig"))
                if sheets:
                    return sheets
            except Exception as exc:
                errors.append(f"csv parse: {exc}")
        raise RuntimeError("Could not download the sheet. "
                           + " | ".join(errors[-2:]))


class FileSource(ImportSource):
    """Local CSV / XLSX / JSON file."""
    name = "file"

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def fetch(self) -> list[dict]:
        suffix = self.path.suffix.lower()
        if suffix in (".xlsx", ".xls"):
            return _rows_from_xlsx_bytes(self.path.read_bytes())
        if suffix == ".csv":
            return _rows_from_csv_text(self.path.read_text(encoding="utf-8-sig"),
                                       self.path.stem)
        if suffix == ".json":
            return TextSource(self.path.read_text(), "json").fetch()
        raise ValueError(f"Unsupported file format '{suffix}'")


class TextSource(ImportSource):
    """Pasted clipboard content: CSV or a JSON array of objects."""
    name = "clipboard"

    def __init__(self, content: str, fmt: str = "csv"):
        self.content = content
        self.fmt = fmt

    def fetch(self) -> list[dict]:
        if self.fmt == "json":
            data = json.loads(self.content)
            if isinstance(data, dict):
                data = data.get("recommendations", [])
            if not data:
                return []
            keys = sorted({k for rec in data for k in rec})
            rows = [keys] + [[str(rec.get(k, "") or "") for k in keys]
                             for rec in data]
            return [{"name": "json", "rows": rows}]
        return _rows_from_csv_text(self.content, "pasted")
