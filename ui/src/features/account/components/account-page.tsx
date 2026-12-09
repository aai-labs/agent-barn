"use client";

import { ConnectAiAppPanel } from "@/features/connected-apps/components/connect-ai-app-panel";
import { ConnectedAppsSection } from "@/features/connected-apps/components/connected-apps-section";
import { SlackLinksSection } from "@/features/slack-links/components/slack-links-section";

import { ChangePasswordSection } from "./change-password-section";
import { ApiKeysSection } from "./api-keys-section";

export function AccountPage() {
  return (
    <div>
      <h1
        className="text-[28px] font-semibold tracking-tight m-0 mb-1"
        style={{ color: "var(--ink)" }}
      >
        Account
      </h1>
      <p className="text-[15px] mt-0 mb-8" style={{ color: "var(--ink-3)" }}>
        Personal settings and credentials.
      </p>

      <div className="flex flex-col gap-6">
        <ChangePasswordSection />
        <ConnectAiAppPanel />
        <ConnectedAppsSection />
        <ApiKeysSection />
        <SlackLinksSection />
      </div>
    </div>
  );
}
