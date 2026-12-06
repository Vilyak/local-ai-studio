from __future__ import annotations

from dataclasses import dataclass

from local_ai_studio.core.config import AppSettings
from local_ai_studio.core.database import Database
from local_ai_studio.services.assembly_service import AssemblyService
from local_ai_studio.services.clip_service import ClipService
from local_ai_studio.services.export_service import ExportService
from local_ai_studio.services.project_service import ProjectService
from local_ai_studio.services.render_service import RenderService
from local_ai_studio.services.workflow_service import WorkflowService


@dataclass(frozen=True)
class Services:
    settings: AppSettings
    database: Database
    projects: ProjectService
    clips: ClipService
    exports: ExportService
    workflows: WorkflowService
    renders: RenderService
    assemblies: AssemblyService


def build_services(settings: AppSettings) -> Services:
    settings.ensure_directories()
    database = Database(settings.database_path)
    database.initialize()
    projects = ProjectService(database, settings)
    clips = ClipService(database)
    exports = ExportService(projects, clips)
    workflows = WorkflowService(settings)
    renders = RenderService(database, settings, projects, clips, workflows)
    assemblies = AssemblyService(settings, projects, clips)
    return Services(
        settings=settings,
        database=database,
        projects=projects,
        clips=clips,
        exports=exports,
        workflows=workflows,
        renders=renders,
        assemblies=assemblies,
    )
