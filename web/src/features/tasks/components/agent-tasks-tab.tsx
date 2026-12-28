import { DateRangePicker } from "@/components/date-range-picker";
import { ViewToggle } from "@/components/view-toggle";

import { useAgentPageSearch } from "@/features/agents/hooks/use-agent-page-search";
import type { Agent } from "@/features/agents/schemas";

import { useTasks } from "../hooks/use-agent-tasks";
import { useOpenTask } from "../hooks/use-open-task";
import type { AgentTaskStatus } from "../schemas";
import {
  DEFAULT_TASK_WINDOW_LABEL,
  taskWindow,
  TASK_STATUS_OPTIONS,
  TASK_VIEW_OPTIONS,
  windowEmptyMessage,
} from "../utils";
import { TaskBoard } from "./task-board";
import { TaskDetailDialog } from "./task-detail-dialog";
import { TaskFilterSelect } from "./task-filter-select";
import { TaskList } from "./task-list";

const EMPTY = "This Agent hasn't recorded any tasks yet.";

/** Shown to people who may see the Agent's Tasks. */
export function AgentTasksTab({ agent }: { agent: Agent }) {
  const [{ taskView: view, taskStatus: status, taskFrom, taskTo }, setSearch] = useAgentPageSearch();
  const [openTask, setOpenTask] = useOpenTask();
  const scope = { kind: "agent", agentId: agent.id } as const;
  const dates = taskWindow(taskFrom, taskTo);
  // Shared with the board's empty check: whether the Agent has recorded anything at all.
  const recordedAny = useTasks(scope, null).total > 0;
  const open = (task: { agentId: string; id: string }) => setOpenTask({ agentId: task.agentId, taskId: task.id });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="m-0 text-[0.86rem]" style={{ color: "var(--ink-3)" }}>
          What {agent.name} has worked on, and the files it produced.
        </p>
        <div className="flex flex-wrap items-end gap-3">
          <DateRangePicker
            from={taskFrom ?? ""}
            to={taskTo ?? ""}
            onChange={(from, to) => setSearch({ taskFrom: from || undefined, taskTo: to || undefined })}
            placeholder={DEFAULT_TASK_WINDOW_LABEL}
            width="16rem"
            ariaLabel="Date range"
          />
          {/* The board's columns already split Tasks by status. */}
          {view === "list" && (
            <TaskFilterSelect
              label="Status"
              allLabel="All statuses"
              value={status}
              options={TASK_STATUS_OPTIONS}
              onChange={(next) => setSearch({ taskStatus: (next ?? undefined) as AgentTaskStatus | undefined })}
            />
          )}
          <ViewToggle
            views={TASK_VIEW_OPTIONS}
            value={view}
            // The board has no status filter, so one left over must not narrow the list later.
            onChange={(next) =>
              setSearch(next === "board" ? { taskView: next, taskStatus: undefined } : { taskView: next })
            }
          />
        </div>
      </div>
      {view === "board" ? (
        <TaskBoard scope={scope} dates={dates} emptyMessage={EMPTY} columnHeading="h3" onOpen={open} />
      ) : (
        <TaskList
          scope={scope}
          status={status ?? null}
          dates={dates}
          emptyMessage={status ? "No tasks with this status." : recordedAny ? windowEmptyMessage(dates.picked) : EMPTY}
          onOpen={open}
        />
      )}
      <TaskDetailDialog openTask={openTask} onClose={() => setOpenTask(null)} />
    </div>
  );
}
