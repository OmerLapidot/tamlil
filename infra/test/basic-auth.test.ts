import { describe, it, expect } from 'vitest';
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as vm from 'node:vm';

// base64("owner:pw-owner") / base64("guest:pw-guest") — fixed, known per-user
// credentials used only in this test, standing in for the real
// TAMLIL_USERS_FILE-derived map built at synth time.
const OWNER_B64 = 'b3duZXI6cHctb3duZXI=';
const GUEST_B64 = 'Z3Vlc3Q6cHctZ3Vlc3Q=';
// base64("nope:nope") — a credential that is not in the users map at all.
const UNKNOWN_B64 = 'bm9wZTpub3Bl';

const USERS = {
  [`Basic ${OWNER_B64}`]: 'owner',
  [`Basic ${GUEST_B64}`]: 'guest',
};

/**
 * Loads infra/functions/basic-auth.js (a CloudFront Function — plain
 * `function handler(event){...}` with no module system) and evaluates it
 * in an isolated VM context, substituting the __USERS_JSON__ placeholder
 * the same way lib/app-stack.ts does at synth time. Returns the resulting
 * `handler` function so tests can invoke it directly.
 */
function loadHandler(): (event: unknown) => unknown {
  const source = fs.readFileSync(path.join(__dirname, '../functions/basic-auth.js'), 'utf-8');
  const substituted = source.replaceAll('__USERS_JSON__', JSON.stringify(USERS));
  return vm.runInNewContext(`${substituted}\nhandler;`);
}

function makeEvent(
  uri: string,
  authorizationHeaderValue?: string,
  extraHeaders?: Record<string, { value: string }>,
) {
  const headers: Record<string, { value: string }> = { ...extraHeaders };
  if (authorizationHeaderValue !== undefined) {
    headers.authorization = { value: authorizationHeaderValue };
  }
  return {
    version: '1.0',
    context: { eventType: 'viewer-request' },
    viewer: { ip: '1.2.3.4' },
    request: { method: 'GET', uri, querystring: {}, headers, cookies: {} },
  };
}

describe('basic-auth CloudFront function (multi-user)', () => {
  it('returns 401 with WWW-Authenticate when no Authorization header is present', () => {
    const handler = loadHandler();
    const event = makeEvent('/');

    const result = handler(event) as any;

    expect(result.statusCode).toBe(401);
    expect(result.statusDescription).toBe('Unauthorized');
    expect(result.headers['www-authenticate'].value).toBe('Basic realm="Tamlil"');
  });

  it('returns 401 when the Authorization header matches no user', () => {
    const handler = loadHandler();
    const event = makeEvent('/', `Basic ${UNKNOWN_B64}`);

    const result = handler(event) as any;

    expect(result.statusCode).toBe(401);
    expect(result.headers['www-authenticate'].value).toBe('Basic realm="Tamlil"');
  });

  it('passes the request through as owner for a valid owner credential, stamping x-tamlil-user and stripping authorization', () => {
    const handler = loadHandler();
    const event = makeEvent('/', `Basic ${OWNER_B64}`);

    const result = handler(event) as any;

    expect(result).toBe(event.request);
    expect(result.headers['x-tamlil-user'].value).toBe('owner');
    expect(result.headers.authorization).toBeUndefined();
  });

  it('passes the request through as guest for a valid guest credential', () => {
    const handler = loadHandler();
    const event = makeEvent('/', `Basic ${GUEST_B64}`);

    const result = handler(event) as any;

    expect(result).toBe(event.request);
    expect(result.headers['x-tamlil-user'].value).toBe('guest');
    expect(result.headers.authorization).toBeUndefined();
  });

  it('overwrites a client-supplied x-tamlil-user header (anti-spoof)', () => {
    const handler = loadHandler();
    // Client authenticates as guest but tries to smuggle in x-tamlil-user: owner.
    const event = makeEvent('/', `Basic ${GUEST_B64}`, { 'x-tamlil-user': { value: 'owner' } });

    const result = handler(event) as any;

    expect(result).toBe(event.request);
    expect(result.headers['x-tamlil-user'].value).toBe('guest');
  });

  it('allows /audio/<user>/... when the authenticated user matches the path segment', () => {
    const handler = loadHandler();
    const event = makeEvent('/audio/owner/rec1.m4a', `Basic ${OWNER_B64}`);

    const result = handler(event) as any;

    expect(result).toBe(event.request);
    expect(result.headers['x-tamlil-user'].value).toBe('owner');
  });

  it('returns 403 for /audio/<user>/... when the authenticated user does not match the path segment', () => {
    const handler = loadHandler();
    const event = makeEvent('/audio/owner/rec1.m4a', `Basic ${GUEST_B64}`);

    const result = handler(event) as any;

    expect(result.statusCode).toBe(403);
    expect(result.statusDescription).toBe('Forbidden');
  });

  it('allows /audio/<user>/... for a second user accessing their own audio', () => {
    const handler = loadHandler();
    const event = makeEvent('/audio/guest/x.m4a', `Basic ${GUEST_B64}`);

    const result = handler(event) as any;

    expect(result).toBe(event.request);
    expect(result.headers['x-tamlil-user'].value).toBe('guest');
  });

  it('returns 403 for /audio/ with no user segment (defense-in-depth, cannot fall through)', () => {
    const handler = loadHandler();
    const event = makeEvent('/audio/', `Basic ${OWNER_B64}`);

    const result = handler(event) as any;

    expect(result.statusCode).toBe(403);
    expect(result.statusDescription).toBe('Forbidden');
  });

  it('returns 403 for /audio//x.m4a where the user segment is empty', () => {
    const handler = loadHandler();
    const event = makeEvent('/audio//x.m4a', `Basic ${OWNER_B64}`);

    const result = handler(event) as any;

    expect(result.statusCode).toBe(403);
    expect(result.statusDescription).toBe('Forbidden');
  });
});
