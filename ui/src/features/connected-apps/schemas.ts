import { z } from "zod";

export const AccessModeSchema = z.enum(["READ_ONLY", "FULL"]);

export const AuthorizationRequestSchema = z.object({
  id: z.string(),
  clientId: z.string(),
  clientName: z.string().nullable(),
  clientIdIsUrl: z.boolean(),
  redirectOrigin: z.string(),
  loopbackOnly: z.boolean(),
  requestedAccessMode: AccessModeSchema,
  organizationId: z.string(),
  organizationName: z.string(),
  expiresAt: z.string(),
});

export const AuthorizationDecisionSchema = z.object({ redirectUrl: z.string() });

export type AccessMode = z.infer<typeof AccessModeSchema>;
export type AuthorizationRequest = z.infer<typeof AuthorizationRequestSchema>;
export type AuthorizationDecision = z.infer<typeof AuthorizationDecisionSchema>;
