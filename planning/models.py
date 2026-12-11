"""Validated request, place and itinerary models shared by the application."""

import base64
import binascii
from datetime import date, datetime
from io import BytesIO
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, HttpUrl, StringConstraints, field_validator, model_validator
from PIL import Image

Category = Literal["景点", "餐厅", "活动"]
Preference = Literal["美食", "历史文化", "自然风光", "小众景点", "拍照"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Platform = Literal["携程旅行", "中国旅游新闻网", "高德地图", "小红书", "大众点评", "大麦", "活动网", "秀动", "OpenStreetMap", "联网搜索"]
EvidenceType = Literal["place", "guide", "rating", "review", "reference"]


class Evidence(BaseModel):
    id: str
    platform: Platform
    kind: EvidenceType
    origin: Literal["live", "imported", "mock"]
    collected_at: datetime
    url: HttpUrl | None = None
    text: str = Field(default="", max_length=6000)
    rating: float | None = Field(default=None, ge=0)
    rating_scale: float | None = Field(default=None, gt=0)


class SourceImport(BaseModel):
    platform: Literal["携程旅行", "中国旅游新闻网", "大众点评"]
    kind: Literal["place", "guide", "rating", "review"] = "guide"
    url: HttpUrl | None = None
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    category: Category = "景点"
    address: str = Field(default="", max_length=400)
    text: str = Field(default="", max_length=6000)
    rating: float | None = Field(default=None, ge=0, le=100)
    rating_scale: float = Field(default=5, gt=0, le=100)

    @model_validator(mode="after")
    def has_material(self):
        self.text = self.text.strip()
        self.address = self.address.strip()
        if self.rating is not None and (not self.name or self.rating > self.rating_scale):
            raise ValueError("导入评分时请填写地点名称，且评分不能高于满分")
        if self.kind == "rating" and self.rating is None and (self.text or not self.url):
            raise ValueError("请选择评分值和满分，或提交仅含链接的资料")
        if not (self.url or self.text or self.rating is not None or (self.name and self.kind == "place")):
            raise ValueError("请填写链接、文本、评分或商家信息")
        return self


class VisitInput(BaseModel):
    name: Name
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    visited_on: date | None = None


class TripRequest(BaseModel):
    destination: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    start_date: date
    days: int = Field(ge=1, le=21)
    people: int = Field(ge=1, le=50)
    budget: int = Field(ge=0, le=10_000_000)
    preferences: list[Preference] = Field(default_factory=list, max_length=5)
    notes: str = Field(default="", max_length=1000)

    @field_validator("start_date")
    @classmethod
    def valid_date(cls, value):
        if not 1900 <= value.year <= 9998:
            raise ValueError("出行日期超出可用范围")
        return value


class Place(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex, max_length=120)
    name: Name
    category: Category
    minutes: int = Field(default=60, ge=15, le=600)
    cost: float | None = Field(default=None, ge=0, le=100_000)
    score: int | None = Field(default=None, ge=0, le=100)
    reason: str = Field(default="", max_length=600)
    description: str = Field(default="", max_length=1200)
    address: str = Field(default="", max_length=400)
    source: str = Field(default="", max_length=100)
    url: HttpUrl | None = None
    lng: float | None = Field(default=None, ge=-180, le=180)
    lat: float | None = Field(default=None, ge=-90, le=90)
    image: HttpUrl | None = None
    event_start: date | None = None
    event_end: date | None = None
    keep: bool = True
    external: bool = False
    enrichment_status: Literal["not_requested", "complete", "partial", "unavailable"] = "not_requested"
    enrichment_message: str = Field(default="", max_length=240)
    coordinate_datum: Literal["WGS84"] | None = None
    location_source: str = Field(default="", max_length=100)
    location_url: HttpUrl | None = None
    price_kind: Literal["unknown", "source", "estimated"] = "unknown"
    price_estimate_range: tuple[float, float] | None = None
    price_basis: str = Field(default="", max_length=400)
    price_source_url: HttpUrl | None = None
    enrichment_sources: list[HttpUrl] = Field(default_factory=list, max_length=12)
    evidence: list[Evidence] = Field(default_factory=list, max_length=40)

    @field_validator("price_estimate_range")
    @classmethod
    def valid_price_range(cls, value):
        if value is not None and not (0 <= value[0] <= value[1] <= 100_000):
            raise ValueError("估算价格区间无效")
        return value


class ScheduleEntry(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    day: int = Field(ge=0, le=20)
    start: int = Field(ge=0, lt=1440)
    end: int = Field(gt=0, le=1440)
    place: Place

    @model_validator(mode="after")
    def valid_interval(self):
        if self.end <= self.start:
            raise ValueError("结束时间须晚于开始时间")
        return self


class ScheduleUpdate(BaseModel):
    revision: int = Field(ge=0)
    entries: list[ScheduleEntry] = Field(max_length=150)

    @model_validator(mode="after")
    def validate_entries(self):
        if len({entry.id for entry in self.entries}) != len(self.entries):
            raise ValueError("安排 ID 重复")
        self.entries.sort(key=lambda entry: (entry.day, entry.start))
        for previous, current in zip(self.entries, self.entries[1:]):
            if previous.day == current.day and previous.end > current.start:
                raise ValueError("同一天的安排时间不能重叠")
        return self


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1600)]


MAX_IMAGE_BYTES = 3 * 1024 * 1024
MAX_ATTACHMENT_BYTES = 6 * 1024 * 1024


class PromptAttachment(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
    mime_type: Literal["image/png", "image/jpeg", "image/webp", "image/gif"]
    data_url: str = Field(max_length=4 * ((MAX_IMAGE_BYTES + 2) // 3) + 32, repr=False)

    @property
    def byte_size(self):
        encoded = self.data_url.partition(",")[2]
        padding = len(encoded) - len(encoded.rstrip("="))
        return len(encoded) // 4 * 3 - padding

    @model_validator(mode="after")
    def valid_image(self):
        prefix = f"data:{self.mime_type};base64,"
        if not self.data_url.startswith(prefix):
            raise ValueError("图片须为声明格式的 base64 数据，不支持网页地址。")
        try:
            raw = base64.b64decode(self.data_url[len(prefix):], validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("图片的 base64 数据无效。") from None
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            raise ValueError("每张图片须小于或等于 3 MiB。")
        expected = {
            "image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP", "image/gif": "GIF",
        }[self.mime_type]
        signatures = {
            "PNG": raw.startswith(b"\x89PNG\r\n\x1a\n"),
            "JPEG": raw.startswith(b"\xff\xd8\xff"),
            "WEBP": raw.startswith(b"RIFF") and raw[8:12] == b"WEBP",
            "GIF": raw.startswith((b"GIF87a", b"GIF89a")),
        }
        if not signatures[expected]:
            raise ValueError("图片内容与声明格式不一致。")
        try:
            with Image.open(BytesIO(raw)) as image:
                if image.format != expected:
                    raise ValueError("图片格式不一致")
                image.verify()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            raise ValueError("图片损坏或无法读取，请重新选择图片。") from None
        return self


class AssistantRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""
    history: list[ChatMessage] = Field(default_factory=list, max_length=8)
    attachments: list[PromptAttachment] = Field(default_factory=list, max_length=4)
    external_search: bool = True
    enrich_places: bool = False
    fetch_pages: bool = False
    crawler: Literal["auto", "crawl4ai", "scrapling"] = "auto"

    @model_validator(mode="after")
    def online_controls(self):
        if not self.message and not self.attachments:
            raise ValueError("请输入问题或添加一张图片。")
        if sum(image.byte_size for image in self.attachments) > MAX_ATTACHMENT_BYTES:
            raise ValueError("本次图片总大小不能超过 6 MiB。")
        if not self.external_search:
            self.enrich_places = False
            self.fetch_pages = False
            self.crawler = "auto"
        return self
