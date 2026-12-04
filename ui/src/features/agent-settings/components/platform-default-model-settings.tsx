"use client";

import { AppErrorState } from "@/components/app-error-state";
import { ModelSettingCard } from "@/components/settings/model-setting-card";

import { usePlatformDefaultModel } from "../hooks/use-platform-default-model";

export function PlatformDefaultModelSettings() {
  const {
    setting,
    isLoadingSetting,
    settingError,
    reloadSetting,
    availableModels,
    isLoadingModels,
    modelsError,
    reloadModels,
    saveModel,
    isSavingModel,
    saveError,
    resetSave,
  } = usePlatformDefaultModel();
  if (isLoadingSetting) return <p className="m-0">Loading the default model…</p>;
  if (settingError)
    return (
      <AppErrorState
        error={settingError}
        title="Could not load the default model"
        onRetry={() => void reloadSetting()}
      />
    );

  return (
    <ModelSettingCard
      ariaLabel="Default model"
      fieldLabel="Default model"
      fieldId="default-model"
      summaryTestId="saved-default-model"
      searchPlaceholder="Search models…"
      editHint="Agents without a model of their own, in Organizations without their own default, run this model."
      savedMessage="Default model saved."
      details={[
        { label: "Set by", value: setting?.updatedAt ? "A Platform Administrator" : "This deployment" },
        { label: "Applies to", value: "Organizations without their own default" },
        { label: "Changes reach Agents", value: "At their next start" },
      ]}
      currentModel={setting?.model ?? ""}
      availableModels={availableModels}
      isLoadingModels={isLoadingModels}
      modelsError={modelsError}
      reloadModels={reloadModels}
      saveModel={saveModel}
      isSavingModel={isSavingModel}
      saveError={saveError}
      resetSave={resetSave}
    />
  );
}
