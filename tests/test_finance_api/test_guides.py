"""Panduan untuk aplikasi HP: isinya dari server, jadi ikut berubah begitu bot di-deploy."""

import re

from whatsapp_platform.features.commands.handlers.finance import _HELP_TEXT


async def test_budget_guide_lists_commands_the_app_can_send(client) -> None:
    response = await client.get("/v1/guides/budget")

    assert response.status_code == 200
    guide = response.json()
    assert guide["title"]
    assert guide["examples"], "contoh perintah untuk diketuk di aplikasi"
    for example in guide["examples"]:
        assert example["label"]
        assert example["command"].startswith("!finance budget") or example["command"].startswith("!finance kategori")
    assert all(note for note in guide["notes"])


async def test_budget_guide_matches_the_bots_own_help(client) -> None:
    """Contoh di aplikasi harus perintah yang benar-benar dikenal bot (sama dengan `!finance bantuan`)."""
    documented = set(re.findall(r"`([^`]+)`", _HELP_TEXT))
    guide = (await client.get("/v1/guides/budget")).json()

    for example in guide["examples"]:
        assert example["command"] in documented, example["command"]


async def test_unknown_guide_is_not_found(client) -> None:
    response = await client.get("/v1/guides/tidak-ada")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
