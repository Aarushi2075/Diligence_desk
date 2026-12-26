/** Public build-time configuration. Contains no case data and no secrets. */
export interface AppConfig {
  /** local: synthetic loopback identity for development. cloud: Cognito accounts. */
  mode: "local" | "cloud";
  apiBase: string;
  cognitoDomain: string;
  cognitoClientId: string;
}

const env = import.meta.env;
const address = (value: unknown, fallback: string) => (typeof value === "string" ? value.replace(/\/$/, "") : fallback);

export const config: AppConfig = {
  mode: env.VITE_AUTH_MODE === "cloud" ? "cloud" : "local",
  apiBase: address(env.VITE_API_BASE, "http://127.0.0.1:8000"),
  cognitoDomain: address(env.VITE_COGNITO_DOMAIN, ""),
  cognitoClientId: (env.VITE_COGNITO_CLIENT_ID as string | undefined) ?? "",
};
