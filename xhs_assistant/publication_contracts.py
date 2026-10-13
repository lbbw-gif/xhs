"""Local, browser-free contract shared by the host and the operator core."""
from dataclasses import dataclass, field, asdict
from copy import deepcopy

CORE_VERSION = 'caopanshou-0.5.0-reconstruction.2'


@dataclass(frozen=True)
class PublishJob:
    snapshot_id: str
    sequence: int
    profile_id: str
    images: tuple[str, ...]
    image_hashes: tuple[str, ...]
    title: str
    body: str
    topics: tuple[str, ...]
    bind_product: bool
    product_id: str | None


@dataclass(frozen=True)
class FillTestScope:
    """Explicit in-memory scope for a separately authorized pre-submit test.

    Never loaded from a setting, environment variable or historical record.
    Creating this object is the caller's responsibility after user approval.
    """
    sequence: int
    profile_id: str
    snapshot_id: str

    def validate(self, job, fill_only):
        if (fill_only is not True or type(self.sequence) is not int or self.sequence <= 0
                or not self.profile_id or not self.snapshot_id
                or (job.sequence, job.profile_id, job.snapshot_id) !=
                   (self.sequence, self.profile_id, self.snapshot_id)):
            raise ValueError('仅填写测试必须匹配获准的窗口和冻结快照，禁止发布')


@dataclass
class CoreResult:
    raw: dict
    attempted: bool = False
    success_page: bool = False
    post_warning: bool = False
    stage: str = ''
    logs: str = ''
    screenshots: str = ''
    config: dict = field(default_factory=dict)

    def evidence(self):
        return {'core_version': CORE_VERSION, **asdict(self)}


def content_snapshot(snapshot):
    """Execution options belong to the execution, not to content approval."""
    return {k: deepcopy(v) for k, v in snapshot.items()
            if k not in ('account', 'publication_options')}
