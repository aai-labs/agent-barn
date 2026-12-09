import { LoginForm } from "@/auth/components/login-form";
import { firstValue } from "@/auth/return-path";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string | string[]; next?: string | string[] }>;
}) {
  const { error, next } = await searchParams;
  return <LoginForm signInError={firstValue(error)} origin="login" returnPath={firstValue(next)} />;
}
