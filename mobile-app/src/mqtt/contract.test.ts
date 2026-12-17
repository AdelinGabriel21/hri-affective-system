import assert from 'node:assert/strict';
import { test } from 'node:test';

import { buildPolarTelemetry, buildSessionControl, parseHubMessage } from './contract.ts';

const envelope = (data: unknown, extra = {}) =>
  JSON.stringify({ v: 1, source: 'hub', device: 'fusion_engine', timestamp: 100.5, status: 'ok', mock: false, data, ...extra });

test('session/control start follows the contract', () => {
  assert.deepEqual(buildSessionControl({ command: 'start', interview_type: 'software_junior', adaptive: true }, 5000), {
    v: 1,
    source: 'app',
    device: 'expo_app',
    timestamp: 5,
    status: 'ok',
    mock: false,
    data: { command: 'start', interview_type: 'software_junior', adaptive: true },
  });
});

test('telemetry/polar follows the contract, with and without a signal', () => {
  const data = { hr_bpm: 78, rr_ms: [812, 790], rmssd_ms: 41.5, contact: true };
  const envelope = { v: 1, source: 'polar', device: 'polar_verity_sense_android', timestamp: 5, mock: false };
  assert.deepEqual(buildPolarTelemetry(data, 5000), { ...envelope, status: 'ok', data });
  assert.deepEqual(buildPolarTelemetry(null, 5000), { ...envelope, status: 'no_signal', data: null });
});

test('session/state carries the question, and older hubs without question_text still work', () => {
  const data = { session_id: 's1', phase: 'interview', interview_type: 'software_junior', adaptive: true, question_index: 1, question_count: 6 };
  const asked = parseHubMessage('session/state', envelope({ ...data, question_text: 'Why?' }));
  assert.ok(asked?.topic === 'session/state' && asked.envelope.data);
  assert.equal(asked.envelope.data.question_text, 'Why?');
  const old = parseHubMessage('session/state', envelope(data));
  assert.ok(old?.topic === 'session/state' && old.envelope.data);
  assert.equal(old.envelope.data.question_text, null);
});

test('session/state keeps a missing question count as null, never 0', () => {
  const m = parseHubMessage(
    'session/state',
    envelope({ session_id: 's1', phase: 'interview', interview_type: 'demo', adaptive: true, question_index: 0, question_count: null }),
  );
  assert.ok(m?.topic === 'session/state' && m.envelope.data);
  assert.equal(m.envelope.data.phase, 'interview');
  assert.equal(m.envelope.data.question_index, 0);
  assert.equal(m.envelope.data.question_count, null);
});

test('affect/state accepts extra fields and fills in unknown sources', () => {
  const m = parseHubMessage(
    'affect/state',
    envelope({ session_id: null, valence: null, arousal: 0.4, stress: null, label: 'stressed', sources: { polar: 'ok', eeg: 'new_status' }, fusion_method: 'kalman' }),
  );
  assert.ok(m?.topic === 'affect/state' && m.envelope.data);
  assert.deepEqual(m.envelope.data.sources, { polar: 'ok', eeg: 'missing', cv: 'missing' });
  assert.equal(m.envelope.data.valence, null);
  assert.equal(m.envelope.data.arousal, 0.4);
});

test('data is null when status is not ok', () => {
  const m = parseHubMessage('robot/status', envelope({ state: 'idle' }, { status: 'error' }));
  assert.ok(m);
  assert.equal(m.envelope.data, null);
});

test('junk, other versions and unknown topics are ignored', () => {
  assert.equal(parseHubMessage('affect/state', 'not json'), null);
  assert.equal(parseHubMessage('affect/state', '[]'), null);
  assert.equal(parseHubMessage('affect/state', envelope({}, { v: 2 })), null);
  assert.equal(parseHubMessage('telemetry/polar', envelope({})), null);
});
