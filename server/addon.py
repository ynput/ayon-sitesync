from __future__ import annotations
from typing import Annotated, Any, Type
from nxtools import logging
import os
import re
from fastapi import Path, Query, Response
from pydantic import Field

from ayon_server.addons import BaseServerAddon
from ayon_server.addons.settings_caching import AddonSettingsCache

from ayon_server.access.utils import ensure_entity_access, folder_access_list
from ayon_server.api.dependencies import (
    CurrentUser,
    ProjectName,
    RepresentationID,
    SiteID,
)

from ayon_server.entities.representation import RepresentationEntity
from ayon_server.exceptions import BadRequestException, ForbiddenException
from ayon_server.helpers.roots import get_roots_for_projects
from ayon_server.lib.postgres import Postgres
from ayon_server.types import Platform
from ayon_server.utils import EntityID, SQLTool

from .settings.settings import SiteSyncSettings
from .settings.models import (
    AddSiteModel,
    FileModel,
    RepresentationStateModel,
    SiteSyncParamsModel,
    SiteSyncSitesModel,
    SiteSyncSummaryItem,
    SiteSyncSummaryModel,
    SortByEnum,
    StatusEnum,
    SyncStatusModel,
    RepresentationSiteStateModel,
    RepresentationIdsModel,
    SiteRepresentationsModel,
)

ENTITY_ID_RE = re.compile(r"[0-9a-f]{32}")
EntityIdList = list[Annotated[str, Field(**EntityID.META)]]


class SiteSync(BaseServerAddon):
    settings_model: Type[SiteSyncSettings] = SiteSyncSettings

    frontend_scopes: dict[str, Any] = {"project": {}}

    def initialize(self) -> None:

        self.add_endpoint(
            "/projects_sync_settings",
            self.get_projects_sync_settings,
            method="GET",
        )

        self.add_endpoint(
            "/{project_name}/get_user_sites",
            self.get_user_sites,
            method="GET",
        )

        self.add_endpoint(
            "/{project_name}/params",
            self.get_site_sync_params,
            method="GET",
        )

        self.add_endpoint(
            "/{project_name}/state",
            self.get_site_sync_state,
            method="GET",
        )

        self.add_endpoint(
            "/{project_name}/state/representations",
            self.get_representations_site_sync_state,
            method="GET",
        )

        self.add_endpoint(
            "/{project_name}/state/{representation_id}/{site_name}",  # noqa
            self.set_site_sync_representation_state,
            method="POST",
        )

        self.add_endpoint(
            "/{project_name}/state/{representation_id}/{site_name}",  # noqa
            self.remove_site_sync_representation_state,
            method="DELETE",
        )

        self.add_endpoint(
            "/{project_name}/add_site",
            self.add_site,
            method="POST",
        )

        self.add_endpoint(
            "/{project_name}/remove_site",
            self.remove_site,
            method="POST",
        )

    #
    # GET SYNC SETTINGS OF PROJECTS
    #

    async def get_projects_sync_settings(
        self,
        user: CurrentUser,
        site_id: SiteID,
        variant: str = Query("production", description="Settings variant"),
        platform: Platform | None = Query(
            None,
            description=(
                "Platform of the roots, used if the site isn't registered"
            ),
            example="windows",
        ),
        projectNames: list[str] | None = Query(
            None,
            description="Limit to these projects. All active projects by default",
        ),
    ) -> dict[str, Any]:
        """Sitesync settings of projects, with site roots if sync is enabled.

        Returns in one request what the client otherwise receives with up
        to 3 requests per project: project settings with site overrides,
        and roots of the site for projects that have sync enabled. Projects
        the user can't access are skipped.

        Result: {"projects": {project_name: {"settings": ..., "roots": ...}}}
        """
        query = """
            SELECT name FROM public.projects
            WHERE data->>'isSkeleton' IS DISTINCT FROM 'true'
        """
        args = []
        if projectNames is None:
            query += " AND active IS TRUE"
        else:
            query += " AND name = ANY($1)"
            args.append(projectNames)

        project_names = []
        for row in await Postgres.fetch(f"{query} ORDER BY name", *args):
            try:
                await user.ensure_project_access(row["name"])
            except ForbiddenException:
                continue
            project_names.append(row["name"])

        # Studio overrides are the same for all projects, load them once
        studio_overrides = await self.get_studio_overrides(variant=variant)
        projects = {}
        for project_name in project_names:
            settings_cache = AddonSettingsCache(studio=studio_overrides)
            if site_id:
                settings = await self.get_project_site_settings(
                    project_name,
                    user.name,
                    site_id,
                    variant=variant,
                    settings_cache=settings_cache,
                )
            else:
                settings = await self.get_project_settings(
                    project_name,
                    variant=variant,
                    settings_cache=settings_cache,
                )
            if settings is None:
                continue
            projects[project_name] = {
                "settings": settings.model_dump(by_alias=True),
                "roots": None,
            }

        # Roots are needed only by projects with sync enabled
        enabled_names = [
            project_name
            for project_name, project in projects.items()
            if project["settings"]["enabled"]
        ]
        if enabled_names and (site_id or platform):
            roots_by_project = await get_roots_for_projects(
                user.name, site_id, enabled_names, platform
            )
            for project_name, roots in roots_by_project.items():
                projects[project_name]["roots"] = roots

        return {"projects": projects}

    #
    # GET SITE SYNC PARAMS
    #

    async def get_site_sync_params(
        self,
        project_name: ProjectName,
        user: CurrentUser,
    ) -> SiteSyncParamsModel:

        access_list = await folder_access_list(user, project_name, "read")
        conditions = []
        if access_list is not None:
            conditions.append(f"h.path like ANY ('{{ {','.join(access_list)} }}')")

        query = f"""
            SELECT
                DISTINCT(r.name) as name,
                COUNT (*) OVER () as total_count
            FROM project_{project_name}.representations as r
            INNER JOIN project_{project_name}.versions as v
                ON r.version_id = v.id
            INNER JOIN project_{project_name}.products as p
                ON v.product_id = p.id
            INNER JOIN project_{project_name}.hierarchy as h
                ON p.folder_id = h.id
            {SQLTool.conditions(conditions)}
        """

        total_count = 0
        names = []
        async for row in Postgres.iterate(query):
            total_count = row["total_count"] or 0
            names.append(row["name"])

        return SiteSyncParamsModel(count=total_count, names=names)

    #
    # GET USER SYNC SITES
    #

    async def get_user_sites(
        self,
        project_name: ProjectName,
        user: CurrentUser,
    ) -> SiteSyncSitesModel:
        """Available sites and defaults.

        Admins and managers see all sites. Artists see their registered sites
        plus configured active and remote sites.
        """
        await user.ensure_project_access(project_name)
        site_infos = await Postgres.fetch(
            "SELECT id, data FROM public.sites ORDER BY id"
        )
        own_sites = [
            site for site in site_infos
            if user.name in site["data"].get("users", [])
        ]
        settings = await self.get_project_settings(project_name)
        if settings is None:
            raise BadRequestException("SiteSync settings are not available.")

        def configured_pair(site_settings, site_id):
            active = (
                site_settings.local_setting.active_site
                or site_settings.config.active_site
            ) if site_settings.enabled else "studio"
            remote = (
                site_settings.local_setting.remote_site
                or site_settings.config.remote_site
            )
            return (
                site_id if active == "local" else active,
                site_id if remote == "local" else remote,
            )

        default_site_id = own_sites[0]["id"] if own_sites else None
        active_site, remote_site = configured_pair(settings, default_site_id)
        configured_actives = [active_site]
        configured_remotes = [remote_site]
        for index, site in enumerate(own_sites):
            site_settings = await self.get_project_site_settings(
                project_name, user.name, site["id"]
            )
            if site_settings is None:
                raise BadRequestException("SiteSync settings are not available.")
            active, remote = configured_pair(site_settings, site["id"])
            configured_actives.append(active)
            configured_remotes.append(remote)
            if index == 0:
                active_site, remote_site = active, remote

        if user.is_manager:
            active_sites = list(dict.fromkeys(
                name for name in [
                    "studio",
                    *(site.name for site in settings.sites),
                    *(site["id"] for site in site_infos),
                    *configured_actives,
                    *configured_remotes,
                ]
                if name and name != "local"
            ))
        else:
            active_sites = list(dict.fromkeys([
                *(site["id"] for site in own_sites),
                *(name for name in configured_actives if name),
            ]))
        remote_sites = list(dict.fromkeys([
            *active_sites,
            *(name for name in configured_remotes if name),
        ]))
        if active_site not in active_sites:
            active_site = next(iter(active_sites), None)
        if remote_site not in remote_sites:
            remote_site = next(iter(remote_sites), None)

        return SiteSyncSitesModel(
            active_site=active_sites,
            remote_site=remote_sites,
            default_active_site=active_site,
            default_remote_site=remote_site,
        )


    #
    # GET SITE SYNC OVERAL STATE
    #
    async def get_site_sync_state(
        self,
        project_name: ProjectName,
        user: CurrentUser,
        representationIds: EntityIdList | None = Query(
            None,
            description="Filter by representation ids",
            example="['57cf375c749611ed89de0242ac140004']",
        ),
        repreNameFilter: list[str] | None = Query(None,
            description="Filter by representation name"),
        localSite: str = Query(
            ...,
            description="Name of the local site",
            example="Machine42",
        ),
        remoteSite: str = Query(
            ...,
            description="Name of the remote site",
            example="GDrive",
        ),
        folderFilter: str | None = Query(
            None,
            description="Filter folders by name",
            example="sh042",
        ),
        folderIdsFilter: EntityIdList | None = Query(
            None,
            description="Filter folders by id, eg filtering by asset ids",
            example="['57cf375c749611ed89de0242ac140004']",
        ),
        productFilter: str | None = Query(
            None,
            description="Filter products by name",
            example="animation",
        ),
        versionFilter: int | None = Query(
            None,
            description="Filter products by version",
            example="1",
        ),
        versionIdsFilter: EntityIdList | None = Query(
            None,
            description="Filter versions by ids",
            example="['57cf375c749611ed89de0242ac140004']",
        ),
        localStatusFilter: list[StatusEnum] | None = Query(
            None,
            description=f"List of states to show. Available options: {StatusEnum.__doc__}",
            example=[StatusEnum.QUEUED, StatusEnum.IN_PROGRESS],
        ),
        remoteStatusFilter: list[StatusEnum] | None = Query(
            None,
            description=f"List of states to show. Available options: {StatusEnum.__doc__}",
            example=[StatusEnum.QUEUED, StatusEnum.IN_PROGRESS],
        ),
        sortBy: SortByEnum = Query(
            SortByEnum.folder,
            description="Sort the result by this value",
            example=SortByEnum.folder,
        ),
        sortDesc: bool = Query(
            False,
            title="Sort descending",
            description="Sort the result in descending order",
        ),
        bothOnly: bool = Query(
            False,
            title="Query only with both sites",
            description="Used for front end UI to show only repres with"
                        " both sides",
        ),
        includeFiles: bool = Query(
            True,
            title="Include files",
            description="Return the files of each representation",
        ),
        # Pagination
        page: int = Query(1, ge=1),
        pageLength: int = Query(50, ge=1),
    ) -> SiteSyncSummaryModel:
        """Return a site sync state.

        Used for querying representations to be synchronized and state of
        versions and representations to show in Loader UI.
        """
        await check_sync_status_table(project_name)
        args = [localSite, remoteSite]
        conditions = []

        if representationIds is not None:
            args.append(representationIds)
            conditions.append(f"r.id = ANY(${len(args)}::text[]::uuid[])")

        if folderFilter:
            args.append(get_contains_pattern(folderFilter))
            conditions.append(f"f.name ILIKE ${len(args)}")

        if folderIdsFilter:
            args.append(folderIdsFilter)
            conditions.append(f"f.id = ANY(${len(args)}::text[]::uuid[])")

        if productFilter:
            args.append(get_contains_pattern(productFilter))
            conditions.append(f"p.name ILIKE ${len(args)}")

        if versionFilter:
            conditions.append(f"v.version = {versionFilter}")

        if versionIdsFilter:
            args.append(versionIdsFilter)
            conditions.append(f"v.id = ANY(${len(args)}::text[]::uuid[])")

        if localStatusFilter:
            statusFilter = [str(s.value) for s in localStatusFilter]
            conditions.append(f"local.status IN ({','.join(statusFilter)})")

        if remoteStatusFilter:
            statusFilter = [str(s.value) for s in remoteStatusFilter]
            conditions.append(f"remote.status IN ({','.join(statusFilter)})")

        if repreNameFilter:
            args.append(repreNameFilter)
            conditions.append(f"r.name = ANY(${len(args)}::text[])")

        access_list = await folder_access_list(user, project_name, "read")
        if access_list is not None:
            conditions.append(f"path like ANY ('{{ {','.join(access_list)} }}')")

        sites_join = "LEFT"
        if bothOnly:
            sites_join = "INNER"

        query = f"""
            SELECT
                f.name as folder,
                p.name as product,
                v.version as version,
                r.name as representation,
                h.path as path,

                r.id as representation_id,
                r.files as representation_files,
                local.data as local_data,
                remote.data as remote_data,
                local.status as localStatus,
                remote.status as remoteStatus,
                v.id as version_id
            FROM
                project_{project_name}.folders as f
            INNER JOIN
                project_{project_name}.products as p
                ON p.folder_id = f.id
            INNER JOIN
                project_{project_name}.versions as v
                ON v.product_id = p.id
            INNER JOIN
                project_{project_name}.representations as r
                ON r.version_id = v.id
            INNER JOIN
                project_{project_name}.hierarchy as h
                ON f.id = h.id
            {sites_join} JOIN
                project_{project_name}.sitesync_files_status as local
                ON local.representation_id = r.id
                AND local.site_name = $1
            {sites_join} JOIN
                project_{project_name}.sitesync_files_status as remote
                ON remote.representation_id = r.id
                AND remote.site_name = $2

            {SQLTool.conditions(conditions)}

            ORDER BY {sortBy.value} {'DESC' if sortDesc else 'ASC'}, r.id
            LIMIT {pageLength}
            OFFSET { (page-1) * pageLength }
        """
        repres = []

        async for row in Postgres.iterate(query, *args):
            files = row["representation_files"]
            file_count = len(files)
            total_size = sum([f.get("size") for f in files])

            ldata = row["local_data"] or {}
            lfiles = ldata.get("files", {})
            lsize = sum([f.get("size") for f in lfiles.values()] or [0])
            ltime = max([f.get("timestamp") for f in lfiles.values()] or [0])

            rdata = row["remote_data"] or {}
            rfiles = rdata.get("files", {})
            rsize = sum([f.get("size") for f in rfiles.values()] or [0])
            rtime = max([f.get("timestamp") for f in rfiles.values()] or [0])

            local_status = SyncStatusModel(
                status=StatusEnum.NOT_AVAILABLE
                if row["localstatus"] is None
                else row["localstatus"],
                totalSize=total_size,
                size=lsize,
                timestamp=ltime,
            )
            remote_status = SyncStatusModel(
                status=StatusEnum.NOT_AVAILABLE
                if row["remotestatus"] is None
                else row["remotestatus"],
                totalSize=total_size,
                size=rsize,
                timestamp=rtime,
            )

            file_list = None
            if includeFiles:
                file_list = []
                for file_info in files:
                    file_id = file_info["id"]
                    local_file = lfiles.get(file_id, {})
                    remote_file = rfiles.get(file_id, {})

                    file_list.append(
                        FileModel(
                            id=file_id,
                            fileHash=file_info["hash"],
                            size=file_info["size"],
                            path=file_info["path"],
                            baseName=os.path.split(file_info["path"])[1],
                            localStatus=SyncStatusModel(
                                status=local_file.get("status",
                                                    StatusEnum.NOT_AVAILABLE),
                                size=local_file.get("size", 0),
                                totalSize=file_info["size"],
                                timestamp=local_file.get("timestamp", 0),
                                message=local_file.get("message", None),
                                retries=local_file.get("retries", 0),
                            ),
                            remoteStatus=SyncStatusModel(
                                status=remote_file.get("status",
                                                    StatusEnum.NOT_AVAILABLE),
                                size=remote_file.get("size", 0),
                                totalSize=file_info["size"],
                                timestamp=remote_file.get("timestamp", 0),
                                message=remote_file.get("message", None),
                                retries=remote_file.get("retries", 0),
                            ),
                        )
                    )

            repres.append(
                SiteSyncSummaryItem.construct(
                    folder=row["folder"],
                    product=row["product"],
                    version=row["version"],
                    representation=row["representation"],
                    representationId=row["representation_id"],
                    fileCount=file_count,
                    size=total_size,
                    localStatus=local_status,
                    remoteStatus=remote_status,
                    files=file_list,
                    version_id=row["version_id"]
                )
            )

        return SiteSyncSummaryModel(representations=repres)


    #
    # SET REPRESENTATION SYNC STATE
    #

    async def set_site_sync_representation_state(
        self,
        post_data: RepresentationStateModel,
        project_name: ProjectName,
        user: CurrentUser,
        representation_id: RepresentationID,
        site_name: str = Path(
            ...
        ),
        reset: bool = Query(False),  # reset existing
    ) -> Response:
        """Adds site information to representation.

        Called after integration to set initial state of representation files on
        sites.
        Called repeatedly during synchronization to update progress/store error
        message
        """
        DEFAULT_PRIORITY = 50
        await ensure_entity_access(
            user, project_name, "representation", representation_id, "read"
        )
        await check_sync_status_table(project_name)

        priority = post_data.priority

        async with Postgres.acquire() as conn:
            async with conn.transaction():
                query = (
                    f"""
                    SELECT priority, data
                    FROM project_{project_name}.sitesync_files_status
                    WHERE representation_id = $1 AND site_name = $2
                    FOR UPDATE
                    """,
                    representation_id,
                    site_name,
                )

                result = await conn.fetch(*query)
                do_insert = not result

                if priority is None:
                    priority = DEFAULT_PRIORITY
                    # Keep priority from existing items
                    if result:
                        priority = result[0]["priority"]

                # reset with new files is required for hero versions
                if reset or do_insert:
                    repre = await RepresentationEntity.load(
                        project_name, representation_id, transaction=conn
                    )

                    files = {}
                    for file_info in repre._payload.files:
                        fhash = file_info.hash
                        files[file_info.id] = {
                            "hash": fhash,
                            "status": StatusEnum.NOT_AVAILABLE,
                            "size": 0,
                            "timestamp": 0,
                        }
                else:
                    files = result[0]["data"].get("files")

                for posted_file in post_data.files:
                    posted_file_id = posted_file.id
                    if posted_file_id not in files:
                        logging.warning(f"{posted_file} not in files")
                        continue
                    files[posted_file_id]["timestamp"] = posted_file.timestamp
                    files[posted_file_id]["status"] = posted_file.status
                    files[posted_file_id]["size"] = posted_file.size

                    if posted_file.message:
                        files[posted_file_id]["message"] = posted_file.message
                    elif "message" in files[posted_file_id]:
                        del files[posted_file_id]["message"]

                    if posted_file.retries:
                        files[posted_file_id]["retries"] = posted_file.retries
                    elif "retries" in files[posted_file_id]:
                        del files[posted_file_id]["retries"]

                status = get_overal_status(files)

                if do_insert:
                    await conn.execute(
                        f"""
                        INSERT INTO project_{project_name}.sitesync_files_status
                        (representation_id, site_name, status, priority, data)
                        VALUES ($1, $2, $3, $4, $5)
                        """,
                        representation_id,
                        site_name,
                        status,
                        priority
,
                        {"files": files},
                    )
                else:
                    await conn.execute(
                        f"""
                        UPDATE project_{project_name}.sitesync_files_status
                        SET status = $1, data = $2, priority = $3
                        WHERE representation_id = $4 AND site_name = $5
                        """,
                        status,
                        {"files": files},
                        priority,
                        representation_id,
                        site_name,
                    )

        return Response(status_code=204)

    async def remove_site_sync_representation_state(
        self,
        project_name: ProjectName,
        user: CurrentUser,
        representation_id: RepresentationID,
        site_name: str = Path(...),  # TODO: add regex validator/dependency here! Important!
    ) -> Response:
        await ensure_entity_access(
            user, project_name, "representation", representation_id, "read"
        )
        await check_sync_status_table(project_name)

        async with Postgres.acquire() as conn:
            async with conn.transaction():
                query = (
                    f"""
                    DELETE
                    FROM project_{project_name}.sitesync_files_status
                    WHERE representation_id = $1 AND site_name = $2
                    """,
                    representation_id,
                    site_name,
                )

                await conn.fetch(*query)

                return Response(status_code=204)

    #
    # ADD OR REMOVE SITE OF REPRESENTATIONS
    #

    async def add_site(
        self,
        post_data: AddSiteModel,
        project_name: ProjectName,
        user: CurrentUser,
    ) -> RepresentationIdsModel:
        """Queue representations to be synced to a site.

        Existing state of the site is reset, its priority is kept.
        Representations without files or in folders the user cannot read
        are skipped.
        """
        representation_ids = validate_representation_ids(
            post_data.representationIds
        )
        if not representation_ids:
            return RepresentationIdsModel(representationIds=[])

        await check_sync_status_table(project_name)
        access_condition = await get_read_access_condition(
            user, project_name
        )
        access_joins = f"""
            INNER JOIN project_{project_name}.versions AS v
                ON v.id = r.version_id
            INNER JOIN project_{project_name}.products AS p
                ON p.id = v.product_id
            INNER JOIN project_{project_name}.hierarchy AS h
                ON h.id = p.folder_id
        """
        queued = StatusEnum.QUEUED.value
        rows = await Postgres.fetch(
            f"""
            WITH selected AS (
                SELECT r.id, r.version_id, p.product_type
                FROM project_{project_name}.representations AS r
                {access_joins}
                WHERE r.id = ANY($1::uuid[]) AND {access_condition}
            ),
            referenced AS (
                SELECT r.id
                FROM selected AS s
                INNER JOIN project_{project_name}.links AS l
                    ON l.output_id = s.version_id
                INNER JOIN project_{project_name}.representations AS r
                    ON r.version_id = l.input_id
                {access_joins}
                WHERE $3::boolean
                    AND s.product_type = 'workfile'
                    AND l.link_type = 'reference|version|version'
                    AND l.input_id != l.output_id
                    AND r.active
                    AND {access_condition}
                    AND NOT EXISTS (
                        SELECT 1
                        FROM project_{project_name}.sitesync_files_status AS st
                        WHERE st.representation_id = r.id
                            AND st.site_name = $2
                            AND st.status = {StatusEnum.SYNCED.value}
                    )
            )
            INSERT INTO project_{project_name}.sitesync_files_status
                (representation_id, site_name, status, data)
            SELECT
                r.id,
                $2,
                {queued},
                jsonb_build_object('files', jsonb_object_agg(
                    f.file->>'id',
                    jsonb_build_object(
                        'hash', f.file->'hash',
                        'status', {queued},
                        'size', COALESCE(f.file->'size', '0'),
                        'timestamp', EXTRACT(EPOCH FROM now())
                    )
                ))
            FROM project_{project_name}.representations AS r
            CROSS JOIN LATERAL jsonb_array_elements(r.files) AS f(file)
            WHERE r.id IN (
                SELECT id FROM selected UNION SELECT id FROM referenced
            )
            GROUP BY r.id
            ORDER BY r.id
            ON CONFLICT (representation_id, site_name)
            DO UPDATE SET status = EXCLUDED.status, data = EXCLUDED.data
            RETURNING representation_id
            """,
            representation_ids,
            post_data.siteName,
            post_data.addReferenced,
        )
        return RepresentationIdsModel(
            representationIds=[row["representation_id"] for row in rows]
        )

    async def remove_site(
        self,
        post_data: SiteRepresentationsModel,
        project_name: ProjectName,
        user: CurrentUser,
    ) -> RepresentationIdsModel:
        """Remove site from representations.

        Representations in folders the user cannot read are skipped.
        Returns ids of representations that had the site.
        """
        representation_ids = validate_representation_ids(
            post_data.representationIds
        )
        if not representation_ids:
            return RepresentationIdsModel(representationIds=[])

        await check_sync_status_table(project_name)
        access_condition = await get_read_access_condition(
            user, project_name
        )
        rows = await Postgres.fetch(
            f"""
            DELETE FROM project_{project_name}.sitesync_files_status AS st
            USING
                project_{project_name}.representations AS r,
                project_{project_name}.versions AS v,
                project_{project_name}.products AS p,
                project_{project_name}.hierarchy AS h
            WHERE st.representation_id = ANY($1::uuid[])
                AND st.site_name = $2
                AND r.id = st.representation_id
                AND v.id = r.version_id
                AND p.id = v.product_id
                AND h.id = p.folder_id
                AND {access_condition}
            RETURNING st.representation_id
            """,
            representation_ids,
            post_data.siteName,
        )
        return RepresentationIdsModel(
            representationIds=[row["representation_id"] for row in rows]
        )

    async def get_representations_site_sync_state(
        self,
        project_name: ProjectName,
        user: CurrentUser,
        representationIds: EntityIdList = Query(
            None,
            description="Filter by representation ids",
            example="['57cf375c749611ed89de0242ac140004']",
        ),
        siteNames: list[str] | None = Query(
            None,
            description="Filter by site names",
            example="['studio']",
        ),
    ) -> list[RepresentationSiteStateModel]:
        """List all sites on all representations and their state

        Representations in folders the user cannot read are skipped.
        """
        await check_sync_status_table(project_name)

        args = [representationIds]
        joins = ""
        conditions = ["s.representation_id = ANY($1::text[]::uuid[])"]

        access_list = await folder_access_list(user, project_name, "read")
        if access_list is not None:
            joins = f"""
            INNER JOIN project_{project_name}.representations AS r
                ON r.id = s.representation_id
            INNER JOIN project_{project_name}.versions AS v
                ON v.id = r.version_id
            INNER JOIN project_{project_name}.products AS p
                ON p.id = v.product_id
            INNER JOIN project_{project_name}.hierarchy AS h
                ON h.id = p.folder_id
            """
            conditions.append(
                f"h.path LIKE ANY ('{{ {','.join(access_list)} }}')"
            )

        if siteNames:
            args.append(siteNames)
            conditions.append("s.site_name = ANY($2::text[])")

        query = f"""
            SELECT s.representation_id, s.site_name, s.status
            FROM project_{project_name}.sitesync_files_status AS s
            {joins}
            {SQLTool.conditions(conditions)}
        """
        repres = []

        async for row in Postgres.iterate(query, *args):
            repres.append(
                RepresentationSiteStateModel(
                    representationId=row["representation_id"],
                    siteName=row["site_name"],
                    status=row["status"]
                )
            )
        return repres

    async def convert_settings_overrides(
        self,
        source_version: str,
        overrides: dict[str, Any],
    ) -> dict[str, Any]:
        """Convert legacy string SFTP roots to a list of root mappings."""
        for site in overrides.get("sites", []):
            sftp_settings = site.get("sftp")
            if not isinstance(sftp_settings, dict):
                continue
            if isinstance(roots := sftp_settings.get("roots"), str):
                sftp_settings["roots"] = (
                    [{"name": "work", "path": roots}] if roots else []
                )
        return await super().convert_settings_overrides(
            source_version, overrides
        )


def get_contains_pattern(value: str) -> str:
    """ILIKE pattern matching 'value' as literal text anywhere."""
    for char in ("\\", "%", "_"):
        value = value.replace(char, f"\\{char}")
    return f"%{value}%"


def validate_representation_ids(representation_ids: list[str]) -> list[str]:
    for representation_id in representation_ids:
        if not ENTITY_ID_RE.fullmatch(representation_id):
            raise BadRequestException("Invalid representation id")
    return representation_ids


async def get_read_access_condition(user, project_name: str) -> str:
    """SQL condition on 'h.path' of folders the user can read."""
    access_list = await folder_access_list(user, project_name, "read")
    if access_list is None:
        return "TRUE"
    return f"h.path LIKE ANY ('{{ {','.join(access_list)} }}')"


def get_overal_status(files: dict) -> StatusEnum:
    all_states = [v.get("status", StatusEnum.NOT_AVAILABLE) for v in files.values()]
    if all(stat == StatusEnum.NOT_AVAILABLE for stat in all_states):
        return StatusEnum.NOT_AVAILABLE
    elif all(stat == StatusEnum.SYNCED for stat in all_states):
        return StatusEnum.SYNCED
    elif any(stat == StatusEnum.FAILED for stat in all_states):
        return StatusEnum.FAILED
    elif any(stat == StatusEnum.IN_PROGRESS for stat in all_states):
        return StatusEnum.IN_PROGRESS
    elif any(stat == StatusEnum.PAUSED for stat in all_states):
        return StatusEnum.PAUSED
    elif any(stat == StatusEnum.QUEUED for stat in all_states):
        return StatusEnum.QUEUED
    return StatusEnum.NOT_AVAILABLE


async def check_sync_status_table(project_name: str) -> None:
    """Checks for existence of `sitesync_files_status` table, creates if not.

    'CREATE INDEX IF NOT EXISTS' locks the table even if the index exists,
    so it runs only for a missing table.
    """
    row = await Postgres.fetchrow(
        "SELECT to_regclass($1) IS NOT NULL AS exists",
        f"project_{project_name}.sitesync_files_status",
    )
    if row["exists"]:
        return

    await Postgres.execute(
        f"CREATE TABLE IF NOT EXISTS project_{project_name}.sitesync_files_status ("
        f"""representation_id UUID NOT NULL REFERENCES project_{project_name}.representations(id) ON DELETE CASCADE,
            site_name VARCHAR NOT NULL,
            status INTEGER NOT NULL DEFAULT -1,
            priority INTEGER NOT NULL DEFAULT 50,
            data JSONB NOT NULL DEFAULT '{{}}'::JSONB,
            PRIMARY KEY (representation_id, site_name)
        );"""
    )
    await Postgres.execute(f"CREATE INDEX IF NOT EXISTS file_status_idx ON project_{project_name}.sitesync_files_status(status);")
    await Postgres.execute(f"CREATE INDEX IF NOT EXISTS file_priority_idx ON project_{project_name}.sitesync_files_status(priority desc);")
