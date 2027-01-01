import re
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.pictures import MAX_PICTURE_BYTES, picture_label, save_picture

PNG = b"\x89PNG\r\n\x1a\n" + b"picture"
JPG = b"\xff\xd8\xff\xe0" + b"picture"
WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 "


@pytest.fixture
def web(tmp_path):
    settings = Settings(tmp_path, tmp_path / "images", None, None, None, frozenset(), None, "http://test", ZoneInfo("Asia/Singapore"), "SGD", False, False)
    with TestClient(create_app(settings), follow_redirects=False) as client:
        client.get("/")
        yield client


def fields(client, **values):
    return {"csrf_token": client.cookies["csrf_token"], "bank": "UOB", "name": "PRVI Miles", "annual_fee": "100", **values}


def stored(tmp_path):
    return sorted(path.name for path in (tmp_path / "images").iterdir())


def selected(html):
    return re.search(r'name="image_filename"[^>]*value="([^"]*)"', html).group(1)


@pytest.mark.parametrize("data,suffix", [(PNG, ".png"), (JPG, ".jpg"), (WEBP, ".webp")])
def test_an_uploaded_picture_is_saved_and_shown_on_the_card(web, tmp_path, data, suffix):
    created = web.post("/cards", data=fields(web), files={"picture": ("IMG_0001.HEIC", data, "application/octet-stream")})
    assert created.status_code == 303
    [name] = stored(tmp_path)
    assert re.fullmatch(r"UOB_PRVI_Miles-[0-9a-f]{12}" + re.escape(suffix), name)
    assert f"/images/{name}" in web.get(created.headers["location"]).text
    served = web.get(f"/images/{name}")
    assert served.content == data and served.headers["x-content-type-options"] == "nosniff"
    form = web.get(created.headers["location"] + "/edit").text
    assert selected(form) == name and "<span>UOB PRVI Miles</span>" in form


def test_editing_replaces_the_picture_and_saving_without_one_keeps_it(web, tmp_path):
    card = web.post("/cards", data=fields(web), files={"picture": ("a.png", PNG)}).headers["location"]
    first = selected(web.get(card + "/edit").text)
    # Browsers send an empty file part when nothing was chosen.
    assert web.post(card, data=fields(web, image_filename=first), files={"picture": ("", b"")}).status_code == 303
    assert selected(web.get(card + "/edit").text) == first
    # An attached picture wins over whatever the list still says.
    assert web.post(card, data=fields(web, image_filename=first), files={"picture": ("b.jpg", JPG)}).status_code == 303
    assert selected(web.get(card + "/edit").text).endswith(".jpg") and len(stored(tmp_path)) == 2


def test_the_same_picture_is_stored_once(web, tmp_path):
    web.post("/cards", data=fields(web), files={"picture": ("a.png", PNG)})
    web.post("/cards", data=fields(web, name="Another"), files={"picture": ("b.png", PNG)})
    assert len(stored(tmp_path)) == 1


@pytest.mark.parametrize("data,words", [
    (b"<html><script>alert(1)</script></html>", "isn’t a picture"), (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "isn’t a picture"),
    (b"GIF89a", "isn’t a picture"), (b"", "isn’t a picture"), (PNG + bytes(MAX_PICTURE_BYTES), "under 5 MB")],
    ids=["html", "svg", "gif", "empty", "too-large"])
def test_other_files_are_refused_and_the_form_keeps_what_was_typed(web, tmp_path, data, words):
    response = web.post("/cards", data=fields(web, notes="Call the hotline"), files={"picture": ("card.png", data, "image/png")})
    assert response.status_code == 422 and words in response.text and "Call the hotline" in response.text
    assert stored(tmp_path) == [] and "No cards yet" in web.get("/cards").text


def test_a_picture_stays_chosen_when_another_field_needs_fixing(web, tmp_path):
    response = web.post("/cards", data=fields(web, fee_anchor_date="31 Feb 2026"), files={"picture": ("a.png", PNG)})
    assert response.status_code == 422 and selected(response.text) == stored(tmp_path)[0]


def test_upload_needs_the_form_token_and_an_active_card(web, tmp_path):
    assert web.post("/cards", data={**fields(web), "csrf_token": "wrong"}, files={"picture": ("a.png", PNG)}).status_code == 403
    card = web.post("/cards", data=fields(web)).headers["location"]
    assert web.post(card + "/delete", data=fields(web), files={"picture": ("a.png", PNG)}).status_code == 303
    assert web.post(card, data=fields(web), files={"picture": ("a.png", PNG)}).status_code == 422
    assert stored(tmp_path) == []


def test_an_enormous_upload_is_stopped_while_it_arrives(web, tmp_path, monkeypatch):
    monkeypatch.setattr("app.main.MAX_FORM_BYTES", 1000)
    response = web.post("/cards", data=fields(web), files={"picture": ("a.png", PNG + bytes(2000))})
    assert response.status_code == 413 and "under 5 MB" in response.text and stored(tmp_path) == []


def test_a_file_in_a_text_field_is_ignored(web):
    data = fields(web); del data["bank"]
    assert web.post("/cards", data=data, files={"bank": ("x", b"x")}).status_code == 422


def test_names_cannot_leave_the_folder_or_grow_too_long(tmp_path):
    folder = tmp_path / "images"
    for label in ("../../etc/passwd", "..\\..\\evil", "/", "", "a" * 300, "中国银行 " * 50, "con: <b>|?*"):
        name = save_picture(folder, PNG + label.encode(), label)
        assert Path(name).name == name and (folder / name).is_file() and len(name.encode()) < 255
        assert not re.search(r'[\\/:*?"<>|]', name)
    assert [path.name for path in tmp_path.iterdir()] == ["images"]


def test_a_folder_that_cannot_be_written_gives_a_plain_message(tmp_path):
    (tmp_path / "images").write_text("not a folder")
    with pytest.raises(ValueError, match="couldn’t be saved"):
        save_picture(tmp_path / "images", PNG, "UOB")


def test_labels_hide_only_the_fingerprint():
    assert picture_label("UOB_PRVI_Miles-0123456789ab.png") == "UOB PRVI Miles"
    assert picture_label("OCBC_90°N_Visa.png") == "OCBC 90°N Visa" and picture_label("Mari-Card.v2.png") == "Mari-Card.v2"
