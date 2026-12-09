"""Compare tracked/archive bytes without counting Git history as worktree reduction."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile

root, baseline, output = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])

def summarize(items):
    counts = dict(files=0, tracked_bytes=0, python_files=0, python_physical_lines=0,
                  test_python_files=0, tool_python_files=0, document_files=0, document_bytes=0)
    for path, content in items:
        counts['files'] += 1
        counts['tracked_bytes'] += len(content)
        if path.endswith('.py'):
            counts['python_files'] += 1
            counts['python_physical_lines'] += len(content.splitlines())
            counts['test_python_files'] += int(path.startswith('tests/'))
            counts['tool_python_files'] += int(path.startswith('tools/'))
        if path.startswith('docs/') or path.endswith('.md'):
            counts['document_files'] += 1
            counts['document_bytes'] += len(content)
    return counts

archive = subprocess.check_output(['git', '-C', str(root), 'archive', '--format=tar', baseline])
with tarfile.open(fileobj=io.BytesIO(archive)) as stream:
    before = summarize((m.name, stream.extractfile(m).read()) for m in stream if m.isfile())
paths = subprocess.check_output(['git', '-C', str(root), 'ls-files', '-z', '--cached', '--others', '--exclude-standard']).decode().split('\0')
after = summarize((p, (root/p).read_bytes()) for p in sorted(set(paths)) if p and (root/p).is_file())
result = dict(baseline=baseline, definitions=dict(physical_lines='bytes.splitlines()',
    documents='all docs/ files plus Markdown outside docs/', worktree='tracked and nonignored new regular files; excludes .git, ignored environments/build/cache/results; logical bytes, not allocated disk blocks',
    git_history='unchanged; not measured as worktree savings'), before=before, after=after,
    delta={k: after[k]-before[k] for k in before})
output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
print(json.dumps(result, indent=2))
