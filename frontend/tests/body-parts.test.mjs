import assert from 'node:assert/strict';
import test from 'node:test';
import { trainedParts } from '../src/features/b/bodyParts.ts';

test('the server body_regions become the parts the muscle model colours, in a fixed order', () => {
  assert.deepEqual(trainedParts([['core'], ['lower_body'], ['core']]), ['core', 'lower']);
  assert.deepEqual(trainedParts([['lower_body', 'core'], ['upper_body']]), ['upper', 'core', 'lower']);
});

test('full_body colours all three parts', () => {
  assert.deepEqual(trainedParts([['full_body']]), ['upper', 'core', 'lower']);
});

test('moves without regions (older plans, saved routines) give no parts: no model is shown', () => {
  assert.deepEqual(trainedParts([undefined, []]), []);
  assert.deepEqual(trainedParts([['unknown_region']]), []);
});
