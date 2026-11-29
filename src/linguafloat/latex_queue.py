"""Run an independent LaTeX attempt and retain only its deliverables and receipt."""
from dataclasses import asdict, dataclass, field
from concurrent.futures import CancelledError
from datetime import datetime
import json
from pathlib import Path
import shutil
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from uuid import uuid4

from linguafloat.latex_project import Template, compile_project, render, run, save_zip


@dataclass
class Task:
    name: str
    spec: dict
    preset: Template
    cache: Path
    state: str = '待处理'
    detail: str = ''
    result: object = None
    identity: str = field(default_factory=lambda: uuid4().hex)

    def reset(self):
        self.result = None
        self.detail = ''
        self.state = '待确认' if self.spec.get('path', '').lower().endswith('.pdf') and not self.spec.get('scope') else '待处理'


@dataclass(frozen=True)
class Receipt:
    name: str
    template: str
    time: str
    status: str
    detail: str
    folder: Path

    @property
    def archive(self): return self.folder / 'project.zip'

    @property
    def pdf(self): return self.folder / 'preview.pdf'


def history(root):
    records = []
    for path in root.glob('result-*.json'):
        try:
            records.append(Receipt(folder=root/path.stem.removeprefix('result-'), **json.loads(path.read_text(encoding='utf8'))))
        except (OSError, ValueError, TypeError):
            continue
    return sorted(records, key=lambda r: r.time, reverse=True)


def convert(task, command, root, stage):
    now = datetime.now()
    folder = root / (now.strftime('%Y%m%d-%H%M%S-') + uuid4().hex[:10])
    folder.mkdir(parents=True, exist_ok=False)
    status, detail = '失败', ''
    try:
        spec = dict(task.spec)
        cache = task.cache
        if 'path' in spec:
            stat = Path(spec['path']).stat()
            cache = cache / f'{stat.st_size}-{stat.st_mtime_ns}-{spec.get("scope", "word")}'
        cache.mkdir(parents=True, exist_ok=True)
        manuscript = cache / 'manuscript.json'
        if not manuscript.is_file():
            stage('提取稿件')
            (cache/'request.json').write_text(json.dumps(spec, ensure_ascii=False), encoding='utf8')
            python, entry = command
            worker = entry.parent/'src/linguafloat/latex_manuscript.py' if entry.name=='worker_entry.py' else Path(__file__).with_name('latex_manuscript.py')
            p = run([str(python), str(worker), str(cache)], None, 150)
            if p.returncode: raise ValueError(p.stderr.strip() or '稿件提取失败。')
        with TemporaryDirectory(dir=cache, ignore_cleanup_errors=True) as build:
            project = Path(build)/'project'
            stage('生成工程')
            engine = render(json.loads(manuscript.read_bytes()), task.preset, project, cache/'assets')
            stage('编译预览')
            try:
                if task.preset.key == 'JPCM': raise ValueError('JPCM 预设仅导出源码，需官方 iopjournal.cls。')
                detail = compile_project(project, engine)
                shutil.copyfile(project/'main.pdf', folder/'preview.pdf')
                status = detail
            except (ValueError, OSError, TimeoutExpired) as e:
                status, detail = '已导出工程，未编译', str(e)
                (project/'main.pdf').unlink(missing_ok=True)
            stage('保存工程')
            save_zip(project, folder/'project.zip')
    except CancelledError:
        status, detail = '已取消', '已在阶段边界停止。'
        (folder/'preview.pdf').unlink(missing_ok=True)
    except Exception as e:
        status, detail = '失败', str(e) or type(e).__name__
    receipt = Receipt(task.name, task.preset.label, now.isoformat(timespec='microseconds'), status, detail, folder)
    data = asdict(receipt); del data['folder']
    part = root/f'result-{folder.name}.tmp'
    part.write_text(json.dumps(data, ensure_ascii=False), encoding='utf8'); part.replace(part.with_suffix('.json'))
    return receipt
