"use client";

import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

import type { TeamView } from "../components/team-filters";

/** Whether the Team page shows cards or a list; this browser remembers the choice. */
export const useTeamViewStore = create<{ view: TeamView; setView: (view: TeamView) => void }>()(
  persist(
    (set) => ({
      view: "grid",
      setView: (view) => set({ view }),
    }),
    { name: "team-view", storage: createJSONStorage(() => localStorage) },
  ),
);
