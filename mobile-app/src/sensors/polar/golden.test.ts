// The phone must treat the armband's notifications exactly like the Python reader. The fixture comes from
// sensory-inputs/polar-strap/make_golden_fixture.py, which runs the same bytes through polar_reader.py.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import type { PolarData } from '../../mqtt/contract.ts';
import { PolarState, type PolarPacket } from './polarState.ts';
import { parseStartPpiResponse } from './protocol.ts';

type Event =
  | { t: number; kind: 'connect' | 'disconnect' }
  | { t: number; kind: 'hr' | 'ppi'; hex: string }
  | { t: number; kind: 'publish'; expect: PolarPacket };

const recordings: { name: string; events: Event[] }[] = JSON.parse(
  readFileSync(new URL('./golden.fixture.json', import.meta.url), 'utf8'),
);

const TOLERANCE = 0.1 + 1e-9; // both sides round to 0.1

function assertClose(actual: number | null, expected: number | null, label: string) {
  if (actual === null || expected === null) assert.equal(actual, expected, label);
  else assert.ok(Math.abs(actual - expected) <= TOLERANCE, `${label}: ${actual}, Python has ${expected}`);
}

function assertSameData(actual: PolarData, expected: PolarData, at: string) {
  assertClose(actual.rmssd_ms, expected.rmssd_ms, `RMSSD ${at}`);
  assertClose(actual.hr_bpm, expected.hr_bpm, `heart rate ${at}`);
  assert.deepEqual(actual.rr_ms, expected.rr_ms, `RR intervals ${at}`);
  assert.equal(actual.contact, expected.contact, `contact ${at}`);
}

for (const { name, events } of recordings) {
  test(`same output as polar_reader.py: ${name}`, () => {
    const state = new PolarState();
    let packets = 0;
    for (const event of events) {
      if (event.kind === 'publish') {
        const { status, data, reason, hrSource } = state.takePacket(event.t);
        const { expect } = event;
        const at = `at t=${event.t}`;
        assert.deepEqual([status, reason, hrSource], [expect.status, expect.reason, expect.hrSource], at);
        if (data && expect.data) assertSameData(data, expect.data, at);
        packets += 1;
      } else if (event.kind === 'hr') state.onHrNotification(Buffer.from(event.hex, 'hex'), event.t);
      else if (event.kind === 'ppi') state.onPmdData(Buffer.from(event.hex, 'hex'), event.t);
      else if (event.kind === 'connect') state.onConnected();
      else state.onDisconnected();
    }
    assert.ok(packets > 50, 'the fixture should cover at least a minute');
  });
}

test('the answer to the start command', () => {
  assert.equal(parseStartPpiResponse(Uint8Array.of(0xf0, 0x02, 0x03, 0x00, 0x00)), 0);
  assert.equal(parseStartPpiResponse(Uint8Array.of(0xf0, 0x02, 0x03, 0x06)), 6);
  assert.equal(parseStartPpiResponse(Uint8Array.of(0xf0, 0x03, 0x03, 0x00)), null); // answer to "stop"
  assert.equal(parseStartPpiResponse(Uint8Array.of(0xf0, 0x02)), null);
});
