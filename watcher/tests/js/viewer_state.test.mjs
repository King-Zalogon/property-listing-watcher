import {test} from 'node:test';
import assert from 'node:assert/strict';
import {parseLocationHash, rememberableList, visitTransition, VISIT_GAP_MS} from '../../../web/navigation-state.js';
import {groupByProperty, sortRows} from '../../../web/listing-state.js';
test('routes preserve filters, encoded text and an empty default', () => {
  assert.equal(parseLocationHash('').path, '/');
  const route = parseLocationHash('#/all?hood=Villa%20Urquiza&sort=price');
  assert.equal(route.path, '/all');
  assert.equal(route.params.get('hood'), 'Villa Urquiza');
  assert.equal(route.params.get('sort'), 'price');
});
test('missing sort values stay last in both directions without mutating rows', () => {
  const rows = [{id:1, usd_price:null}, {id:2, usd_price:80}, {id:3, usd_price:20}];
  assert.deepEqual(sortRows(rows, 'price', 'asc').map(r=>r.id), [3,2,1]);
  assert.deepEqual(sortRows(rows, 'price', 'desc').map(r=>r.id), [2,3,1]);
  assert.deepEqual(rows.map(r=>r.id), [1,2,3]);
});
test('property identity keeps unknown units apart and chooses the cheapest publication', () => {
  const rows = [{id:1, property_id:9, usd_price:100}, {id:2, property_id:9, usd_price:80}, {id:3}, {id:4}];
  const groups = groupByProperty(rows);
  assert.equal(groups.length, 3);
  assert.equal(groups[0].lead.id, 2);
  assert.deepEqual(groups[0].others.map(r=>r.id), [1]);
});
test('visits preserve the previous baseline until the exact gap is exceeded', () => {
  const now = Date.parse('2026-10-18T12:00:00Z');
  assert.deepEqual(visitTransition(null, now), {baseline:null, patch:{previous_visit_at:null,last_visit_at:new Date(now).toISOString()}});
  const state = {last_visit_at:new Date(now-VISIT_GAP_MS).toISOString(), previous_visit_at:'2026-10-17T12:00:00.000Z'};
  assert.equal(visitTransition(state, now).baseline.toISOString(), state.previous_visit_at);
  assert.equal(visitTransition(state, now+1).baseline.toISOString(), state.last_visit_at);
  assert.equal(visitTransition({last_visit_at:new Date(now).toISOString()}, now).patch, null);
});

test('only list routes are remembered for the listing back link, filters intact', () => {
  assert.equal(rememberableList('#/?show=dismissed&sort=price'), '#/?show=dismissed&sort=price');
  assert.equal(rememberableList('#/all?hood=Palermo'), '#/all?hood=Palermo');
  assert.equal(rememberableList(''), '#/');
  assert.equal(rememberableList('#/listing/5'), null);
  assert.equal(rememberableList('#/account'), null);
});

import {listingIdsFromHrefs, listingNeighbors} from '../../../web/navigation-state.js';

test('listingIdsFromHrefs keeps order, drops repeats and non-listing links', () => {
  assert.deepEqual(
    listingIdsFromHrefs(['#/listing/a', '#/all', '#/listing/b?x=1', '#/listing/a', null]),
    ['a', 'b'],
  );
});

test('listingNeighbors gives prev/next/position, null at the ends or when unknown', () => {
  const ids = ['a', 'b', 'c'];
  assert.deepEqual(listingNeighbors(ids, 'a'), {prev: null, next: 'b', index: 1, total: 3});
  assert.deepEqual(listingNeighbors(ids, 'c'), {prev: 'b', next: null, index: 3, total: 3});
  assert.equal(listingNeighbors(ids, 'z'), null);
  assert.equal(listingNeighbors(undefined, 'a'), null);
});
