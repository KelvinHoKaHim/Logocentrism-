"""Harbor Lights must not remain the web/player default or client fallback."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
MOBILE_SRC = REPO_ROOT / "apps" / "mobile" / "src"
HARBOR_LIGHTS_TITLE = "Harbor Lights / 維港燈影"


def _read(relative: str) -> str:
    return (MOBILE_SRC / relative).read_text(encoding="utf-8")


def test_client_does_not_use_harbor_lights_as_default_or_fallback() -> None:
    demo_data = _read("api/demoData.ts")
    client = _read("api/client.ts")
    player = _read("audio/AudioPlayerContext.tsx")
    player_screen = _read("app/player.tsx")
    library = _read("app/(tabs)/library.tsx")
    studio = _read("app/(tabs)/studio.tsx")

    assert "export const DEMO_BOOKS: BookResponse[] = [];" in demo_data
    assert "Mei-Ling Ho" not in demo_data
    assert "return DEMO_BOOKS" not in client
    assert "DEMO_BOOKS[0]" not in client
    assert "DEMO_BOOKS" not in player
    assert "useState<BookResponse | null>(null)" in player
    assert "Harbor Lights" not in player
    assert "Choose a book from Library" in player_screen
    assert HARBOR_LIGHTS_TITLE not in library
    assert "00000000-0000-4000-8000-00000000d001" not in studio
    assert "Victoria_Harbour_Nocturne.epub" not in studio
