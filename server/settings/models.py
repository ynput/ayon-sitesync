import enum
import time

from ayon_server.types import Field, OPModel


class StatusEnum(enum.IntEnum):
    """
    -1 : State is not available
    0 : Transfer in progress
    1 : File is queued for Transfer
    2 : Transfer failed
    3 : Tranfer is paused
    4 : File/representation is fully synchronized
    """

    NOT_AVAILABLE = -1
    IN_PROGRESS = 0
    QUEUED = 1
    FAILED = 2
    PAUSED = 3
    SYNCED = 4


class SortByEnum(enum.Enum):
    folder: str = "folder"
    product: str = "product"
    version: str = "version"
    representation: str = "representation"
    localStatus: str = "localStatus"
    remoteStatus: str = "remoteStatus"


class SyncStatusModel(OPModel):
    status: StatusEnum = Field(StatusEnum.NOT_AVAILABLE)
    size: int = Field(0)
    totalSize: int = Field(0)
    timestamp: int = Field(default_factory=time.time)
    message: str | None = Field(None)
    retries: int = Field(0)


class SyncStatusPostModel(SyncStatusModel):
    fileHash: str
    id: str


class FileModel(OPModel):
    id: str
    fileHash: str
    size: int
    path: str
    baseName: str
    localStatus: SyncStatusModel
    remoteStatus: SyncStatusModel


class SiteSyncSummaryItem(OPModel):
    folder: str = Field(...)
    product: str = Field(...)
    version: int = Field(...)
    representation: str = Field(...)
    representationId: str = Field(...)
    fileCount: int = Field(...)
    size: int = Field(..., description="Total size of all files")
    localStatus: SyncStatusModel
    remoteStatus: SyncStatusModel
    version_id: str = Field(...)

    files: list[FileModel] | None = Field(
        None,
        description="List of individual files. Available in single-representation mode",
    )


class SiteSyncSummaryModel(OPModel):
    representations: list[SiteSyncSummaryItem] = Field(...)


class SiteSyncParamsModel(OPModel):
    count: int
    names: list[str] = Field(default_factory=list)


class RepresentationStateModel(OPModel):
    files: list[SyncStatusPostModel]
    priority: int | None = Field(None)


class UserSyncSites(OPModel):
    localSite: str = Field(...)
    remoteSite: str = Field(...)


class SiteSyncSitesModel(OPModel):
    active_site: list[str] = Field(..., alias="active_site")
    remote_site: list[str] = Field(..., alias="remote_site")
    default_active_site: str | None = Field(None, alias="default_active_site")
    default_remote_site: str | None = Field(None, alias="default_remote_site")


class RepresentationSiteStateModel(OPModel):
    """High level model to get all sites status on representations"""
    representationId: str = Field(...)
    siteName: str = Field(...)
    status: StatusEnum = Field(StatusEnum.NOT_AVAILABLE)


class SiteRepresentationsModel(OPModel):
    siteName: str = Field(..., min_length=1, description="Site name")
    representationIds: list[str] = Field(
        ..., description="Representation ids"
    )


class AddSiteModel(SiteRepresentationsModel):
    addReferenced: bool = Field(
        False,
        description=(
            "Add the site also to representations referenced by selected"
            " workfiles, unless they are synced there already"
        ),
    )


class RepresentationIdsModel(OPModel):
    representationIds: list[str] = Field(
        ..., description="Changed representation ids"
    )
