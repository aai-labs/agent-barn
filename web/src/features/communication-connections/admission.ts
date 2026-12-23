// Admission outcomes whose stored name does not say what happened to the message.
// `user_denied` covers every Platform's "this person may not talk to the Agent":
// an Email sender missing from the allowlist, a Teams DM from someone not chosen.
const ADMISSION_NAMES: Record<string, string> = {
  user_denied: "sender_not_allowed",
};

export function admissionName(disposition: string): string {
  return ADMISSION_NAMES[disposition] ?? disposition;
}
