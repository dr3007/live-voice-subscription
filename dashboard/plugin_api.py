"""Authenticated Hermes settings API for Live Voice Subscription, scoped to this installed home."""
import importlib.util
from pathlib import Path
import sys

from fastapi import APIRouter, HTTPException, Request

ROOT = Path(__file__).resolve().parent.parent


PACKAGE = "live_voice_subscription_plugin"


def _load_control():
    """Load the plugin directory as a uniquely named package so its relative
    imports work without putting generic module names on Hermes's sys.path."""
    if PACKAGE not in sys.modules:
        spec = importlib.util.spec_from_file_location(PACKAGE, ROOT / "__init__.py",
                                                      submodule_search_locations=[str(ROOT)])
        assert spec is not None and spec.loader is not None
        package = importlib.util.module_from_spec(spec)
        sys.modules[PACKAGE] = package
        spec.loader.exec_module(package)
    return importlib.import_module(PACKAGE + ".control")


control = _load_control()
router = APIRouter()


def authorize(request):
    from hermes_cli.web_server import _require_token
    from hermes_cli.config import get_config_path
    _require_token(request)
    if get_config_path().parent.resolve() != ROOT.parent.parent.resolve():
        raise HTTPException(409, "Select the profile where Live Voice Subscription is installed.")


@router.get("/providers")
def providers(request: Request):
    authorize(request)
    from hermes_cli.config import load_config_readonly
    try:
        return control.voice_settings.selections(ROOT, load_config_readonly() or {})
    except (OSError, ValueError, KeyError):
        raise HTTPException(409, "Live voice is not set up for this profile.") from None


@router.put("/providers/{surface}/{provider}")
def choose(surface: str, provider: str, request: Request, voice: str | None = None):
    authorize(request)
    try:
        return control.choose(surface, provider, voice)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (OSError, KeyError):
        raise HTTPException(409, "Could not save. Check the bridge configuration and selected profile.") from None


@router.get("/health")
def health(request: Request):
    authorize(request)
    data = control.status()
    data.pop("selection", None)
    return data


@router.post("/test/{provider}")
def test(provider: str, request: Request):
    authorize(request)
    return control.test(provider)
