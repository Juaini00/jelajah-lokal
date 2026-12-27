// Local development in two steps: `pnpm local:setup` once, then `pnpm local:dev`.
import { spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { parseEnv } from 'node:util';

process.chdir(fileURLToPath(new URL('..', import.meta.url)));
const api = ['run', '--directory', 'apps/api'];
const compose = ['compose', '-f', 'infra/compose.yaml', '--env-file', '.env'];

function run(command, args, env = {}) {
  console.log(`\n> ${command} ${args.join(' ')}`);
  const { status, error } = spawnSync(command, args, { stdio: 'inherit', env: { ...process.env, ...env } });
  if (error || status) {
    console.error(error?.code === 'ENOENT' ? `${command} is not installed.` : 'Setup stopped. Fix the error above and run it again; finished steps are safe to repeat.');
    process.exit(1);
  }
}

function writeEnv() {
  if (existsSync('.env')) return console.log('Using the existing .env.');
  const secret = () => randomBytes(32).toString('hex');
  const password = secret();
  const database = name => `postgresql+asyncpg://jelajah:${password}@127.0.0.1:55438/${name}`;
  const values = {
    API_CONTENT_TOKEN: secret(), ADMIN_SESSION_SECRET: secret(), MCP_API_KEY: secret(), POSTGRES_PASSWORD: password,
    DATABASE_URL: database('jelajah'), TEST_DATABASE_URL: database('jelajah_test'),
  };
  const text = readFileSync('.env.example', 'utf8').replace(/^([A-Z_]+)=$/gm, (line, key) => (values[key] ? `${key}=${values[key]}` : line));
  writeFileSync('.env', text, { mode: 0o600 });
  console.log('Created .env with random local secrets. Add Gemini and Cloudinary keys there if you want AI suggestions and uploads.');
}

function setup() {
  writeEnv();
  run('docker', [...compose, 'up', '-d', '--wait']);
  run('docker', [...compose, 'exec', '-T', 'postgres', 'sh', '-c', 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tc "SELECT 1 FROM pg_database WHERE datname = \'jelajah_test\'" | grep -q 1 || createdb -U "$POSTGRES_USER" jelajah_test']);
  run('uv', [...api, 'alembic', 'upgrade', 'head']);
  run('uv', [...api, 'alembic', 'upgrade', 'head'], { DATABASE_URL: parseEnv(readFileSync('.env', 'utf8')).TEST_DATABASE_URL });
  console.log('\nChoose a password (at least 12 characters) for the local "admin" account.');
  run('uv', [...api, 'python', '-m', 'scripts.bootstrap', '--username', 'admin', '--role', 'admin', '--if-missing']);
  run('uv', [...api, 'python', '-m', 'scripts.seed']);
  run('pnpm', ['--filter', 'admin', 'build']);
  console.log('\nReady. Start everything with: pnpm local:dev');
}

function dev() {
  if (!existsSync('.env')) { console.error('No .env yet. Run pnpm local:setup first.'); process.exit(1); }
  process.loadEnvFile('.env');
  const children = [
    spawn('uv', [...api, 'uvicorn', 'app.main:app', '--reload', '--host', '127.0.0.1', '--port', '8000'], { stdio: 'inherit' }),
    // Started without pnpm in between, so stopping it really stops it.
    spawn(process.execPath, ['node_modules/astro/bin/astro.mjs', 'dev', '--host', '127.0.0.1'], { stdio: 'inherit', cwd: 'apps/web' }),
  ];
  const stop = () => children.forEach(child => child.kill());
  children.forEach(child => child.on('exit', stop));
  process.on('SIGINT', stop);
  process.on('SIGTERM', stop);
  console.log('Reader site http://127.0.0.1:4321 · editor http://127.0.0.1:8000/admin/');
}

({ setup, dev })[process.argv[2]]?.();
