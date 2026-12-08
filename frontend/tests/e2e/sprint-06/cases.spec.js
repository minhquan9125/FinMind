import { test } from '@playwright/test';
import { makeSprint } from '../support/sprint.js';

const { items, run } = makeSprint(6);
for (const entry of items) {
  if (entry.plan.browser) {
    test(entry.title, entry.details, async ({ browser }, info) => run(entry, browser, info));
  } else {
    test(entry.title, entry.details, async ({}, info) => run(entry, undefined, info));
  }
}
