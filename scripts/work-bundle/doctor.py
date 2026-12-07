import io
from contextlib import redirect_stdout

from core import *
from infrastructure import find_workspace_root
from project import inspect_project, project_failures


def _metadata_version(workspace_root: Path) -> str:
    meta_path = workspace_root / '.work-bundle' / 'project.yaml'
    if not meta_path.is_file():
        return ''
    try:
        doc = parse_yaml_mapping(read(meta_path), source='project metadata')
        return str(doc.get('metadata_version') or '').strip()
    except Exception:
        return ''


def cmd_doctor(args: list[str], report: bool = False) -> int:
    parser = WBArgumentParser(prog='wb.py render-doctor-report' if report else 'wb.py doctor')
    parser.add_argument('project_root', nargs='?', help='Workspace or project root path')
    parser.add_argument('--workspace-root', help='Workspace container root path')
    parser.add_argument('--project-root', dest='project_root_opt', help='Workspace or member project root path')
    parsed = parser.parse_args(args)
    candidates = [
        value for value in (parsed.project_root, parsed.workspace_root, parsed.project_root_opt)
        if value
    ]
    if not candidates:
        parser.error('the following arguments are required: project_root')
    resolved_candidates = {Path(value).expanduser().resolve() for value in candidates}
    if len(resolved_candidates) > 1:
        parser.error('conflicting workspace/project root arguments')
    project_root = next(iter(resolved_candidates))

    ws_root = (
        project_root
        if (project_root / '.work-bundle' / 'project.yaml').is_file()
        else find_workspace_root(project_root)
    )
    if ws_root is not None and _metadata_version(ws_root) == '4':
        from control_plane import cmd_doctor_workspace

        if not report:
            return cmd_doctor_workspace([str(ws_root)], command_name='doctor')
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_doctor_workspace([str(ws_root)], command_name='render-doctor-report')
        try:
            payload = json.loads(buf.getvalue())
        except Exception:
            payload = {}
        v4_failures: list[str] = []
        for section in ('portable', 'local_binding', 'source_layout'):
            block = payload.get(section)
            if isinstance(block, dict):
                v4_failures.extend(str(item) for item in (block.get('failures') or []))
        readiness = payload.get('execution_readiness')
        if isinstance(readiness, dict):
            v4_failures.extend(str(item) for item in (readiness.get('execution_readiness_failures') or []))
        status = payload.get('status') or ('passed' if rc == 0 else 'issues-found')
        print('# Doctor Report\n')
        print('## Status\n')
        print(status)
        print('\n## Target\n')
        print(ws_root)
        print('\n## Errors\n')
        print('none' if not v4_failures else '\n'.join(f'- {failure}' for failure in v4_failures))
        print('\n## Files Changed\nnone')
        return rc

    data = inspect_project(project_root)
    failures = project_failures(data, strict=False)
    if report:
        print('# Doctor Report\n')
        print('## Status\n')
        print('passed' if not failures else 'issues-found')
        print('\n## Target\n')
        print(project_root)
        print('\n## Errors\n')
        print('none' if not failures else '\n'.join(f'- {failure}' for failure in failures))
        print('\n## Files Changed\nnone')
    else:
        out({'status': 'passed' if not failures else 'issues-found', 'failures': failures, 'files_changed': 'none', 'data': data})
    return 0 if not failures else 1
