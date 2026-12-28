export const agentSettingsKey = {
  all: ["agent-settings"] as const,
  detail: (organizationId: string) => ["agent-settings", organizationId] as const,
  platformDefaultModel: () => ["agent-settings", "platform", "default-model"] as const,
  platformIdleAutostop: () => ["agent-settings", "platform", "idle-autostop"] as const,
  platformModels: () => ["agent-settings", "platform", "models"] as const,
};
