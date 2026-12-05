import { spawnSync } from 'node:child_process';
import { cp, mkdir, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const target = process.argv[2] ?? 'windows';
if (target !== 'windows' && target !== 'linux') {
  throw new Error('Поддерживаемые цели — windows и linux.');
}
const stage = await mkdtemp(join(tmpdir(), 'cnc-desktop-'));
const output = join(root, 'release', target === 'windows' ? 'CNC-Technologist.exe' : 'CNC-Technologist');
try {
  await mkdir(join(root, 'release'), { recursive: true });
  await cp(join(root, 'dist'), join(stage, 'dist'), { recursive: true });
  await cp(join(root, 'desktop', 'main.go'), join(stage, 'main.go'));
  const result = spawnSync('go', ['build', '-trimpath', '-ldflags=-s -w', '-o', output, 'main.go'], {
    cwd: stage,
    env: { ...process.env, CGO_ENABLED: '0', GOOS: target, GOARCH: 'amd64' },
    stdio: 'inherit',
  });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error('Сборка клиента завершилась с ошибкой.');
  console.log(output);
} finally {
  await rm(stage, { recursive: true, force: true });
}
