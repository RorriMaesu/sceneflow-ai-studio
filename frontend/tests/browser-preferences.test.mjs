import test from 'node:test';
import assert from 'node:assert/strict';
import { readPreference, writePreference } from '../src/browser-preferences.ts';

test('browser preference failure cannot interrupt a committed Studio action', t => {
  const savedDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  t.after(() => {
    if (savedDescriptor) Object.defineProperty(globalThis, 'localStorage', savedDescriptor);
    else delete globalThis.localStorage;
  });
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() {
    throw new DOMException('Storage is unavailable', 'SecurityError');
  } });
  assert.equal(readPreference('last-project'), null);
  assert.doesNotThrow(() => writePreference('last-project', 'created-id'));
  assert.doesNotThrow(() => writePreference('last-project', null));
});
