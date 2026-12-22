import { defineConfig, globalIgnores } from "eslint/config";
import pluginRouter from "@tanstack/eslint-plugin-router";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

const eslintConfig = defineConfig([
  ...tseslint.configs.recommended,
  reactHooks.configs.flat.recommended,
  ...pluginRouter.configs["flat/recommended"],
  {
    files: ["src/shared/api/**/*.ts"],
    rules: {
      "@typescript-eslint/no-explicit-any": "off",
    },
  },
  globalIgnores([
    "dist/**",
    // Written by the router plugin from the files under src/routes.
    "src/routeTree.gen.ts",
    // Vendored from the assistant-ui registry (`npx assistant-ui add`), not
    // hand-authored — upgrade by re-running the CLI, not by hand-editing.
    "src/components/assistant-ui/**",
  ]),
]);

export default eslintConfig;
