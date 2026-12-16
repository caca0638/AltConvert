"""Pandas-based tabular data conversion engine (CSV <-> XLSX <-> JSON)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from altconvert.engines import BaseEngine, ConversionError

DATA_FORMATS = ("csv", "xlsx", "json")
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _read_json_smart(pd, src: Path):
    """Load JSON arrays, single objects, or nested API payloads into a DataFrame."""
    try:
        return pd.read_json(src)
    except ValueError:
        raw = json.loads(src.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            # If a single top-level key wraps a list of dicts (e.g. {"items": [...]}), unwrap it.
            list_keys = [k for k, v in raw.items() if isinstance(v, list)]
            if len(list_keys) == 1 and len(raw) == 1:
                inner = raw[list_keys[0]]
                return pd.json_normalize(inner) if inner else pd.DataFrame()
            return pd.json_normalize(raw)
        if isinstance(raw, list):
            return pd.json_normalize(raw) if raw else pd.DataFrame()
        return pd.DataFrame({"value": [raw]})


def _prepare_df_for_excel(pd, df):
    """Strip Excel-incompatible timezones and XML-illegal control characters."""
    out = df.copy()
    for idx in range(out.shape[1]):
        series = out.iloc[:, idx]
        if isinstance(series.dtype, pd.DatetimeTZDtype):
            out.iloc[:, idx] = series.dt.tz_localize(None)
        elif pd.api.types.is_string_dtype(series.dtype) or pd.api.types.is_object_dtype(
            series.dtype
        ):
            out.iloc[:, idx] = series.map(
                lambda v: _XML_ILLEGAL_RE.sub("", v) if isinstance(v, str) else v
            )
    return out


def _read_csv_smart(pd, src: Path):
    """Read CSV trying common Turkish/UTF-8 encodings and auto-detected delimiters."""
    last_exc: Exception | None = None
    for enc in ("utf-8-sig", "utf-8", "cp1254", "cp1252", "latin1"):
        try:
            return pd.read_csv(src, encoding=enc, sep=None, engine="python")
        except UnicodeDecodeError as exc:
            last_exc = exc
            continue
        except Exception as exc:
            last_exc = exc
            try:
                return pd.read_csv(src, encoding=enc)
            except Exception as inner_exc:
                last_exc = inner_exc
    if last_exc is not None:
        raise last_exc
    return pd.read_csv(src)


class PandasEngine(BaseEngine):
    id = "pandas"
    display_name = "Pandas"
    installable = False

    def is_available(self) -> bool:
        try:
            import openpyxl  # noqa: F401
            import pandas  # noqa: F401

            return True
        except ImportError:
            return False

    def supported_conversions(self) -> set[tuple[str, str]]:
        return {
            (s, d) for s in DATA_FORMATS for d in DATA_FORMATS if s != d
        }

    def convert(self, src: Path, dst: Path) -> None:
        try:
            import pandas as pd
        except ImportError as exc:
            raise ConversionError("pandas veya openpyxl yüklü değil.") from exc

        src_ext = src.suffix.lower().lstrip(".")
        dst_ext = dst.suffix.lower().lstrip(".")

        try:
            if src_ext == "csv":
                df = _read_csv_smart(pd, src)
            elif src_ext == "xlsx":
                df = pd.read_excel(src)
            elif src_ext == "json":
                df = _read_json_smart(pd, src)
            else:
                raise ConversionError(f"Desteklenmeyen kaynak format: {src_ext}")

            if dst_ext == "csv":
                df.to_csv(dst, index=False, encoding="utf-8-sig")
            elif dst_ext == "xlsx":
                _prepare_df_for_excel(pd, df).to_excel(dst, index=False)
            elif dst_ext == "json":
                df.to_json(dst, orient="records", force_ascii=False, indent=2)
            else:
                raise ConversionError(f"Desteklenmeyen hedef format: {dst_ext}")
        except ConversionError:
            dst.unlink(missing_ok=True)
            raise
        except Exception as exc:
            dst.unlink(missing_ok=True)
            raise ConversionError(f"Veri dönüştürülemedi ({src.name}): {exc}") from exc
