// Run a real hookreel session and write website/demo-data.json from what it printed.
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { connect, createServer } from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { runCommand, writeDemoData } from './capture-helpers.mjs';

const REPO = fileURLToPath(new URL('../../', import.meta.url));
const HOOK_PATH = '/webhooks/payments';
const INSTALL = 'uvx hookreel listen --to http://localhost:8000';
const TIMEOUT_MS = 15_000;

function findPython() {
  const candidates = [
    process.env.PYTHON,
    path.join(REPO, '.venv', 'Scripts', 'python.exe'),
    path.join(REPO, '.venv', 'bin', 'python'),
  ];
  const python = candidates.find((file) => file && existsSync(file));
  if (!python) throw new Error('No .venv found. Create it as in CONTRIBUTING.md, or set PYTHON to an interpreter path.');
  return python;
}

/** Reserve both ports together, so they cannot be the same. */
async function freePorts() {
  const servers = [createServer(), createServer()];
  await Promise.all(servers.map((s) => new Promise((ok, fail) => s.once('error', fail).listen(0, '127.0.0.1', ok))));
  const ports = servers.map((s) => s.address().port);
  await Promise.all(servers.map((s) => new Promise((ok) => s.close(ok))));
  return ports;
}

/** Start a long-running process and collect its output. */
function start(command, args, options) {
  const child = spawn(command, args, { ...options, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
  const service = { child, stdout: '', stderr: '', failure: null };
  child.stdout.setEncoding('utf8').on('data', (chunk) => (service.stdout += chunk));
  child.stderr.setEncoding('utf8').on('data', (chunk) => (service.stderr += chunk));
  child.on('error', (error) => (service.failure = error.message));
  child.on('exit', (code, signal) => (service.failure ??= `exited with ${code ?? signal}`));
  return service;
}

/** Kill by the PID of the child we started, and wait until it is gone. */
async function stop({ child }) {
  if (child.pid === undefined || child.exitCode !== null || child.signalCode !== null) return;
  const exited = new Promise((resolve) => child.once('exit', resolve));
  process.kill(child.pid);
  await exited;
}

async function waitFor(description, running, check) {
  const deadline = Date.now() + TIMEOUT_MS;
  while (!(await check())) {
    if (running.failure) throw new Error(`${description}: process ${running.failure}\n${running.stderr}`);
    if (Date.now() > deadline) throw new Error(`Timed out: ${description}\n${running.stdout}${running.stderr}`);
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

function accepts(port) {
  return new Promise((resolve) => {
    const socket = connect(port, '127.0.0.1');
    socket.once('connect', () => resolve(true)).once('error', () => resolve(false));
    socket.once('connect', () => socket.destroy());
  });
}

const lineCount = (text) => text.split('\n').length - 1;

async function session() {
  const python = findPython();
  const workDir = await mkdtemp(path.join(os.tmpdir(), 'hookreel-demo-'));
  const running = [];
  try {
    const [appPort, proxyPort] = await freePorts();
    // The session uses free ports so it cannot clash with a running app. The demo shows the
    // documented defaults instead: 8000 for the app and 4040 for the proxy. Nothing else is changed.
    const withDefaultPorts = (text) =>
      text
        .replaceAll('\r\n', '\n')
        .replaceAll(`localhost:${appPort}`, 'localhost:8000')
        .replaceAll(`127.0.0.1:${proxyPort}`, '127.0.0.1:4040');

    const receiver = start(python, [path.join(REPO, 'examples', 'receiver.py'), String(appPort)], { cwd: workDir });
    running.push(receiver);
    await waitFor('start the example receiver', receiver, () => accepts(appPort));

    // The default database path is relative, so running in workDir keeps the database temporary.
    const env = { ...process.env, PYTHONUTF8: '1' };
    delete env.HOOKREEL_DB;
    const target = `http://localhost:${appPort}`;
    const proxy = start(python, ['-m', 'hookreel', 'listen', '--to', target, '--port', String(proxyPort)], {
      cwd: workDir,
      env,
    });
    running.push(proxy);
    await waitFor('start hookreel listen', proxy, () => lineCount(proxy.stdout) >= 2);
    const printed = [proxy.stdout];

    for (const name of ['payment-v1.json', 'payment-v2.json']) {
      const before = proxy.stdout.length;
      const response = await fetch(`http://127.0.0.1:${proxyPort}${HOOK_PATH}`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: await readFile(path.join(REPO, 'examples', name)),
        signal: AbortSignal.timeout(TIMEOUT_MS),
      });
      if (!response.ok) throw new Error(`${name}: the proxy answered ${response.status}`);
      await response.arrayBuffer();
      await waitFor(`log ${name}`, proxy, () => proxy.stdout.indexOf('\n', before) !== -1);
      printed.push(proxy.stdout.slice(before));
    }

    const hookreel = async (expected, ...args) => {
      const result = await runCommand(python, ['-m', 'hookreel', ...args], { cwd: workDir, env: { HOOKREEL_DB: '' } });
      if (result.code !== expected) {
        throw new Error(`hookreel ${args.join(' ')}: expected exit code ${expected}, got ${result.code}\n${result.output}`);
      }
      return withDefaultPorts(result.output);
    };
    return {
      listen: printed.map(withDefaultPorts),
      list: await hookreel(0, 'list'),
      replay: await hookreel(0, 'replay', '1'),
      diff: await hookreel(1, 'diff', '1', '2'),
    };
  } finally {
    for (const service of running.reverse()) await stop(service);
    await rm(workDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
  }
}

const output = await session();
const [banner, first, second] = output.listen;
// The social card has room for about eight lines, so it shows the end of the diff.
const ogText = output.diff.slice(output.diff.indexOf('Type changed\n'));

await writeDemoData(path.join(REPO, 'website', 'demo-data.json'), {
  product: 'hookreel',
  tagline: 'Record webhooks once. Replay and diff them locally.',
  install: INSTALL,
  url: 'https://hookreel.pages.dev',
  accent: '#22d3ee',
  timing: { titleMs: 3000, closingMs: 4500 },
  og: { command: 'hookreel diff 1 2', text: ogText },
  scenes: [
    {
      title: 'Record',
      caption: 'The proxy forwards each webhook to your app and records it.',
      hold: 5500,
      steps: [
        { type: 'command', text: INSTALL },
        { type: 'output', text: banner },
        { type: 'pause', ms: 1500 },
        { type: 'output', text: first },
        { type: 'pause', ms: 1500 },
        { type: 'output', text: second },
      ],
    },
    {
      title: 'Replay',
      caption: 'Send a recorded webhook to your app again, without opening the provider dashboard.',
      hold: 5000,
      steps: [
        { type: 'command', text: 'hookreel list' },
        { type: 'output', text: output.list },
        { type: 'pause', ms: 4500 },
        { type: 'command', text: 'hookreel replay 1' },
        { type: 'output', text: output.replay },
      ],
    },
    {
      title: 'Diff',
      caption: 'See which JSON fields were added, removed or changed type between two deliveries.',
      hold: 10500,
      steps: [
        { type: 'command', text: 'hookreel diff 1 2' },
        { type: 'output', text: output.diff },
      ],
    },
  ],
});
for (const text of [...output.listen, output.list, output.replay, output.diff]) process.stdout.write(text);
