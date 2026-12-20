"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { CurrentUserSchema } from "@/auth/schemas";
import { currentUserContextKey } from "@/auth/utils";
import { useCurrentUser } from "@/auth/providers/user-context-provider";
import { agentsKey } from "@/features/agents/utils";
import { organizationMembersKey } from "@/features/organizations/utils";
import { api } from "@/shared/api";

const ProfileSchema = z.object({
  fullName: z
    .string()
    .trim()
    .min(1, { message: "Name is required" })
    .max(200, { message: "Name must be 200 characters or fewer" }),
});

type ProfileData = z.infer<typeof ProfileSchema>;

const UpdatedUserSchema = CurrentUserSchema.pick({ fullName: true });

export function ProfileSection() {
  const { user } = useCurrentUser();

  return (
    <section aria-labelledby="profile-heading" className="af-card px-6 py-5">
      <h2 id="profile-heading" className="text-[16px] font-semibold mb-1" style={{ color: "var(--ink)" }}>
        Profile
      </h2>
      <p className="text-[13.5px] mt-0 mb-4" style={{ color: "var(--ink-3)" }}>
        Your name is shown to your teammates and on the Agents you create.
      </p>

      <ProfileForm email={user.email} fullName={user.fullName ?? ""} />
    </section>
  );
}

function ProfileForm({ email, fullName }: { email: string; fullName: string }) {
  const queryClient = useQueryClient();
  const {
    register,
    handleSubmit,
    reset,
    formState: { errors, isDirty },
  } = useForm<ProfileData>({
    resolver: zodResolver(ProfileSchema),
    defaultValues: { fullName },
  });

  const mutation = useMutation({
    mutationFn: (values: ProfileData) =>
      api.post("/api/v1/auth/me", { full_name: values.fullName }, { schema: UpdatedUserSchema }),
    onSuccess: (response) => {
      // Start again from the name the server kept (trimmed), so Save is off until it changes.
      reset({ fullName: response.data.fullName ?? "" });
      toast.success("Name updated");
      void queryClient.invalidateQueries({ queryKey: currentUserContextKey.all });
      // Agents show their creator by name, and member lists show each member's name.
      void queryClient.invalidateQueries({ queryKey: agentsKey.all });
      void queryClient.invalidateQueries({ queryKey: organizationMembersKey.all });
    },
    onError: (error) => {
      toast.error(error instanceof Error ? error.message : "Failed to update name");
    },
  });

  return (
    <form onSubmit={handleSubmit((values) => mutation.mutate(values))} className="flex flex-col gap-4">
      <div>
        <label htmlFor="fullName" className="block font-medium text-[13.5px] mb-1.5" style={{ color: "var(--ink)" }}>
          Name
        </label>
        <input
          id="fullName"
          type="text"
          autoComplete="name"
          maxLength={200}
          className="af-input"
          aria-invalid={!!errors.fullName}
          aria-describedby={errors.fullName ? "fullName-error" : undefined}
          {...register("fullName")}
        />
        {errors.fullName && (
          <p id="fullName-error" className="text-[12.5px] mt-1" style={{ color: "var(--err)" }}>
            {errors.fullName.message}
          </p>
        )}
      </div>

      <dl className="m-0">
        <dt className="block font-medium text-[13.5px] mb-1.5" style={{ color: "var(--ink)" }}>
          Email
        </dt>
        <dd className="text-[14px] m-0" style={{ color: "var(--ink-2)" }}>
          {email}
        </dd>
      </dl>

      <div className="flex justify-end mt-1">
        <button type="submit" className="af-btn af-btn-primary" disabled={!isDirty || mutation.isPending}>
          {mutation.isPending ? "Saving…" : "Save name"}
        </button>
      </div>
    </form>
  );
}
