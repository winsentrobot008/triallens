import pytest

from app.services.uploads import UploadError, detect_kind, load_upload, materialize_upload, save_upload
from app.storage import LocalStorage

from .helpers import PNG_1PX


def test_detects_image_and_video_types():
    assert detect_kind(PNG_1PX, "x.png") == "image"
    assert detect_kind(b"RIFF\x00\x00\x00\x00WEBPVP8 ", "x.webp") == "image"
    assert detect_kind(b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00", "x.mp4") == "video"
    assert detect_kind(b"\x1aE\xdf\xa3rest", "x.webm") == "video"


def test_rejects_unknown_content_even_with_image_extension():
    with pytest.raises(UploadError) as error:
        detect_kind(b"not really an image", "x.png")
    assert error.value.code == "UPLOAD_INVALID"


def test_saves_image_and_metadata(tmp_path):
    storage = LocalStorage(tmp_path / "objects")
    work = tmp_path / "work"
    work.mkdir()
    metadata = save_upload(
        data=PNG_1PX,
        filename="shot.png",
        storage=storage,
        ffmpeg="ffmpeg",
        language="en",
        work_dir=work,
    )
    assert metadata["kind"] == "image"
    assert metadata["frames"] == ["frame-01.png"]
    assert metadata["frameKeys"] == [f"uploads/{metadata['uploadId']}/frames/frame-01.png"]
    loaded = load_upload(storage, metadata["uploadId"])
    assert loaded is not None
    assert loaded["frameKeys"]
    assert loaded["sourceName"] == "shot.png"
    paths = materialize_upload(storage, loaded, work)
    assert len(paths) == 1 and paths[0].is_file()


def test_rejects_bad_upload_id(tmp_path):
    storage = LocalStorage(tmp_path / "objects")
    assert load_upload(storage, "../etc/passwd") is None
    assert load_upload(storage, "0" * 32) is None


def test_legacy_metadata_without_frame_keys_is_readable(tmp_path):
    storage = LocalStorage(tmp_path / "objects")
    upload_id = "a" * 32
    storage.put_bytes(
        f"uploads/{upload_id}/metadata.json",
        b'{"uploadId":"%s","kind":"image","frames":["frame-01.png"]}' % upload_id.encode(),
        "application/json",
    )
    storage.put_bytes(f"uploads/{upload_id}/frames/frame-01.png", PNG_1PX)
    metadata = load_upload(storage, upload_id)
    assert metadata is not None
    assert metadata["frameKeys"] == [f"uploads/{upload_id}/frames/frame-01.png"]
    paths = materialize_upload(storage, metadata, tmp_path / "work")
    assert len(paths) == 1 and paths[0].read_bytes() == PNG_1PX
