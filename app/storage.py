"""Storage abstraction: local files for development, S3-compatible object storage in the cloud.

All report artefacts use logical POSIX keys such as
``reports/<id>/screenshots/01-entry.png``. The local driver maps them under a
root directory (the existing ``data/`` layout), while the S3 driver prefixes
them for R2/S3 and never exposes credentials.
"""

from __future__ import annotations

import mimetypes
import shutil
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from .config import Settings


class StorageError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class StoredObject:
    stream: BinaryIO
    content_type: str
    size: int | None = None


class Storage(ABC):
    @abstractmethod
    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None: ...

    @abstractmethod
    def get_bytes(self, key: str) -> bytes | None: ...

    @abstractmethod
    def open_stream(self, key: str) -> StoredObject | None: ...

    def get_stream(self, key: str) -> StoredObject | None:
        return self.open_stream(key)

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    @abstractmethod
    def delete_keys(self, keys: list[str]) -> None: ...

    @abstractmethod
    def delete_prefix(self, prefix: str) -> None: ...

    @abstractmethod
    def list_keys(self, prefix: str = "") -> list[str]: ...


def _normalize_key(key: str) -> PurePosixPath:
    raw = str(key).replace("\\", "/")
    if not raw or raw.startswith("/") or ":" in raw:
        raise StorageError("STORAGE_KEY_INVALID", "Storage key must be a relative POSIX key.")
    path = PurePosixPath(raw)
    if not path.parts or any(part in {"..", ""} for part in path.parts):
        raise StorageError("STORAGE_KEY_INVALID", "Storage key is invalid.")
    return path


def _content_type(key: str) -> str:
    return mimetypes.guess_type(str(key))[0] or "application/octet-stream"


class LocalStorage(Storage):
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        relative = _normalize_key(key)
        candidate = (self.root / relative).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise StorageError("STORAGE_KEY_INVALID", "Storage key escapes the storage root.")
        return candidate

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        temp.write_bytes(data)
        temp.replace(path)

    def get_bytes(self, key: str) -> bytes | None:
        path = self._path(key)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def open_stream(self, key: str) -> StoredObject | None:
        path = self._path(key)
        try:
            stream = path.open("rb")
        except FileNotFoundError:
            return None
        return StoredObject(stream=stream, content_type=_content_type(key), size=path.stat().st_size)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete_keys(self, keys: list[str]) -> None:
        for key in keys:
            path = self._path(key)
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise StorageError("STORAGE_DELETE_FAILED", f"Could not delete {key}.") from exc

    def delete_prefix(self, prefix: str) -> None:
        relative = _normalize_key(prefix)
        path = self._path(str(relative))
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
            return
        for key in self.list_keys(prefix):
            self.delete_keys([key])

    def list_keys(self, prefix: str = "") -> list[str]:
        base = self.root
        if prefix.strip("/"):
            base = self._path(prefix.rstrip("/"))
            if base.is_file():
                return [prefix.rstrip("/")]
        if not base.exists():
            return []
        return sorted(
            path.relative_to(self.root).as_posix()
            for path in base.rglob("*")
            if path.is_file()
        )


class S3Storage(Storage):
    def __init__(self, settings: Settings) -> None:
        if not settings.s3_bucket:
            raise StorageError("STORAGE_NOT_CONFIGURED", "TRIALLENS_S3_BUCKET is required for S3 storage.")
        try:
            import boto3
            from botocore.config import Config
            from botocore.exceptions import ClientError
        except ImportError as exc:
            raise StorageError(
                "STORAGE_DRIVER_MISSING",
                "Install boto3 to use the S3 storage driver.",
            ) from exc
        self._client_error = ClientError
        self.bucket = settings.s3_bucket
        self.prefix = settings.s3_prefix.strip("/")
        addressing = "path" if settings.s3_force_path_style else "auto"
        region = settings.s3_region or ("auto" if settings.s3_endpoint else "us-east-1")
        if region == "auto" and not settings.s3_endpoint:
            region = "us-east-1"
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint or None,
            region_name=region,
            aws_access_key_id=settings.s3_access_key_id or None,
            aws_secret_access_key=settings.s3_secret_access_key or None,
            config=Config(signature_version="s3v4", s3={"addressing_style": addressing}),
        )

    def _key(self, key: str) -> str:
        relative = str(_normalize_key(key))
        return f"{self.prefix}/{relative}" if self.prefix else relative

    def _logical(self, key: str) -> str:
        if self.prefix and key.startswith(self.prefix + "/"):
            return key[len(self.prefix) + 1 :]
        return key

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=self._key(key),
                Body=data,
                ContentType=content_type,
            )
        except Exception as exc:  # provider errors are surfaced as a storage failure
            raise StorageError("STORAGE_WRITE_FAILED", "Could not write to object storage.") from exc

    def get_bytes(self, key: str) -> bytes | None:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=self._key(key))
        except self._client_error as exc:
            if exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                return None
            raise StorageError("STORAGE_READ_FAILED", "Could not read from object storage.") from exc
        body = response["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def open_stream(self, key: str) -> StoredObject | None:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=self._key(key))
        except self._client_error as exc:
            if exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                return None
            raise StorageError("STORAGE_READ_FAILED", "Could not read from object storage.") from exc
        return StoredObject(
            stream=response["Body"],
            content_type=response.get("ContentType") or _content_type(key),
            size=response.get("ContentLength"),
        )

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=self._key(key))
            return True
        except self._client_error as exc:
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status == 404 or exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                return False
            raise StorageError("STORAGE_READ_FAILED", "Could not check object storage.") from exc

    def delete_keys(self, keys: list[str]) -> None:
        unique = [self._key(key) for key in dict.fromkeys(keys)]
        for start in range(0, len(unique), 1000):
            chunk = unique[start : start + 1000]
            try:
                self.client.delete_objects(
                    Bucket=self.bucket,
                    Delete={"Objects": [{"Key": key} for key in chunk], "Quiet": True},
                )
            except Exception as exc:
                raise StorageError("STORAGE_DELETE_FAILED", "Could not delete object storage keys.") from exc

    def list_keys(self, prefix: str = "") -> list[str]:
        logical_prefix = str(_normalize_key(prefix)) if prefix.strip("/") else ""
        search = f"{self.prefix}/{logical_prefix}" if self.prefix else logical_prefix
        paginator = self.client.get_paginator("list_objects_v2")
        keys: list[str] = []
        try:
            for page in paginator.paginate(Bucket=self.bucket, Prefix=search):
                for item in page.get("Contents", []):
                    keys.append(self._logical(item["Key"]))
        except Exception as exc:
            raise StorageError("STORAGE_LIST_FAILED", "Could not list object storage keys.") from exc
        return sorted(keys)

    def delete_prefix(self, prefix: str) -> None:
        keys = self.list_keys(prefix)
        if keys:
            self.delete_keys(keys)


def create_storage(settings: Settings) -> Storage:
    driver = (settings.storage_driver or "local").lower()
    if driver == "local":
        return LocalStorage(settings.storage_root)
    if driver in {"s3", "r2"}:
        return S3Storage(settings)
    raise StorageError("STORAGE_DRIVER_INVALID", f"Unknown storage driver: {driver}")


def report_prefix(report_id: str) -> str:
    return f"reports/{report_id}"


def report_key(report_id: str, *parts: str) -> str:
    return "/".join([report_prefix(report_id), *[str(part).strip("/") for part in parts if part]])


def upload_prefix(upload_id: str) -> str:
    return f"uploads/{upload_id}"


def upload_key(upload_id: str, *parts: str) -> str:
    return "/".join([upload_prefix(upload_id), *[str(part).strip("/") for part in parts if part]])
