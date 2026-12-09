import { LoginForm } from "@/auth/components/login-form";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string; next?: string }>;
}) {
  const { error, next } = await searchParams;
  return <LoginForm signInError={error} origin="login" returnPath={next} />;
}
