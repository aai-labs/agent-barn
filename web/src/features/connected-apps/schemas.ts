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

export const ConnectedAppSchema = z.object({
  id: z.string(),
  clientId: z.string(),
  clientName: z.string().nullable(),
  organizationId: z.string(),
  organizationName: z.string(),
  accessMode: AccessModeSchema,
  createdAt: z.string(),
  lastUsedAt: z.string().nullable(),
});

export const ConnectedAppListSchema = z.array(ConnectedAppSchema);
export const McpEndpointSchema = z.object({ url: z.string() });

export type ConnectedApp = z.infer<typeof ConnectedAppSchema>;
export type McpEndpoint = z.infer<typeof McpEndpointSchema>;
