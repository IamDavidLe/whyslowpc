"""Small TOML settings file. Secrets belong in keyring, never here."""

import json
import math
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib
from platformdirs import user_config_dir


@dataclass
class Settings:
    ai_provider: str = "none"
    model: str = ""
    warning_level: int = 70
    critical_level: int = 90
    daily_ai_call_cap: int = 20


def config_path() -> Path:
    return Path(user_config_dir("whyslowpc")) / "config.toml"


def load(path: Path | None = None) -> Settings:
    target = path or config_path()
    try:
        data = tomllib.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Settings()
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        reason = str(exc).splitlines()[0]
        print(f"Ignoring config file {target}: {type(exc).__name__}: {reason}", file=sys.stderr)
        return Settings()
    defaults = Settings()
    return Settings(
        ai_provider=_coerce_str(data.get("ai_provider"), defaults.ai_provider),
        model=_coerce_str(data.get("model"), defaults.model),
        warning_level=_coerce_int("warning_level", data.get("warning_level"),
                                  defaults.warning_level),
        critical_level=_coerce_int("critical_level", data.get("critical_level"),
                                   defaults.critical_level),
        daily_ai_call_cap=_coerce_int("daily_ai_call_cap", data.get("daily_ai_call_cap"),
                                      defaults.daily_ai_call_cap),
    )


def _coerce_str(value: object, default: str) -> str:
    return value if isinstance(value, str) else default


def _coerce_int(key: str, value: object, default: int) -> int:
    if type(value) is int:
        number = value
    elif isinstance(value, str):
        try:
            number = int(value.strip())
        except ValueError:
            return default
    else:
        return default
    if key in {"warning_level", "critical_level"} and not 0 <= number <= 100:
        return default
    if key == "daily_ai_call_cap" and number < 0:
        return default
    return number


def _toml_scalar(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        return repr(value)
    raise TypeError(f"Unsupported TOML setting type: {type(value).__name__}")


def save(settings: Settings, path: Path | None = None) -> None:
    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{key} = {_toml_scalar(value)}" for key, value in asdict(settings).items()]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
