// Author: benoitmarsot

import { test as setup } from "@playwright/test";
import { USERS, authFile, signIn } from "./fixtures";

// Signs each user in once through the Keycloak form and keeps only the SSO cookies for later tests.
for (const user of USERS) {
  setup(`authenticate ${user}`, async ({ browser }) => {
    const context = await browser.newContext({ ignoreHTTPSErrors: true });
    const page = await context.newPage();
    await signIn(page, user);
    await context.storageState({ path: authFile(user) });
    await context.close();
  });
}
