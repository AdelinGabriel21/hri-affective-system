import assert from 'node:assert/strict';
import { test } from 'node:test';

import { baselineSecondsLeft } from '../session/baseline.ts';
import { parseHubMessage } from './contract.ts';
import { hubReducer, initialHubState, isHubAlive, type HubState } from './hubState.ts';

function receive(state: HubState, topic: string, data: object, receivedAt: number, opts: { retained?: boolean; sentAt?: number } = {}) {
  const payload = JSON.stringify({
    v: 1, source: 'hub', device: 'x', timestamp: (opts.sentAt ?? receivedAt) / 1000, status: 'ok', mock: false, data,
  });
  const message = parseHubMessage(topic, payload);
  assert.ok(message);
  return hubReducer(state, { type: 'message', message, retained: opts.retained ?? false, receivedAt });
}

const baseline = { session_id: 's1', phase: 'baseline' };
const noSensors = { sources: { polar: 'stale', eeg: 'missing', cv: 'missing' } };
const polarOk = { sources: { polar: 'ok', eeg: 'missing', cv: 'missing' } };

test('the countdown waits for the first sensor, then runs for 60 s', () => {
  let s = receive(initialHubState, 'session/state', baseline, 1_000);
  s = receive(s, 'affect/state', noSensors, 5_000);
  assert.equal(baselineSecondsLeft(s.baselineStartedAt, 6_000), null);

  s = receive(s, 'affect/state', polarOk, 10_000);
  s = receive(s, 'affect/state', polarOk, 11_000);
  assert.equal(baselineSecondsLeft(s.baselineStartedAt, 10_000), 60);
  assert.equal(baselineSecondsLeft(s.baselineStartedAt, 40_000), 30);
  assert.equal(baselineSecondsLeft(s.baselineStartedAt, 99_000), 0);
});

test('joining a running baseline counts from when the session started', () => {
  let s = receive(initialHubState, 'session/state', baseline, 50_000, { retained: true, sentAt: 20_000 });
  s = receive(s, 'affect/state', polarOk, 50_500);
  assert.equal(baselineSecondsLeft(s.baselineStartedAt, 50_000), 30);
});

test('a new session restarts the countdown', () => {
  let s = receive(initialHubState, 'session/state', baseline, 1_000);
  s = receive(s, 'affect/state', polarOk, 2_000);
  s = receive(s, 'session/state', { ...baseline, session_id: 's2' }, 30_000);
  assert.equal(s.baselineStartedAt, null);
});

test('the hub counts as down when affect/state stops', () => {
  let s = hubReducer(initialHubState, { type: 'connection', status: 'connected' });
  assert.equal(isHubAlive(s, 0), false);
  s = receive(s, 'affect/state', noSensors, 1_000);
  assert.equal(isHubAlive(s, 3_000), true);
  assert.equal(isHubAlive(s, 7_000), false);
});
