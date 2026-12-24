import { Page } from "@playwright/test";

import { BaseInterceptor } from "./base-intercepter.po";

const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * The request for a route's split-off code, under the dev server and a production build.
 * `file` is the route file below `src/routes`, e.g. `_app/oauth/consent.tsx`.
 * - Dev server: `/src/routes/_app/oauth/consent.tsx?tsr-split=component`.
 * - Build: `/assets/consent-<8-character hash>.js`; a `$` in the file name becomes `_`.
 *   The fixed hash length keeps out shared chunks such as `onboarding-shell-<hash>.js`.
 */
export function routeCodeRequest(file: string): RegExp {
  const dev = escape(`/src/routes/${file}`).replace(/\\\$/g, "(?:\\$|%24)") + "\\?tsr-split";
  const chunk = file
    .split("/")
    .pop()!
    .replace(/\.tsx?$/, "")
    .replace(/\$/g, "_");
  const build = `/assets/${escape(chunk)}-[\\w-]{8}\\.js$`;
  return new RegExp(`(?:${dev}|${build})`);
}

export class RouteCodeSupport extends BaseInterceptor {
  constructor(page: Page) {
    super(page);
  }

  /** Fail the route's code, as when a deploy has replaced it while the tab was open. */
  async block(file: string) {
    await this.page.route(routeCodeRequest(file), (route) => route.abort());
  }

  /** Let the route's code arrive again. */
  async unblock(file: string) {
    await this.page.unroute(routeCodeRequest(file));
  }

  /** The route's next code response. */
  async waitForCode(file: string) {
    const pattern = routeCodeRequest(file);
    return this.waitForResponse((response) => pattern.test(response.url()));
  }
}
