"""Small TOML settings file. Secrets belong in keyring, never here."""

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
    defaults = asdict(Settings())
    return Settings(**{key: data.get(key, value) for key, value in defaults.items()})


def save(settings: Settings, path: Path | None = None) -> None:
    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{key} = {value!r}" for key, value in asdict(settings).items()]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
