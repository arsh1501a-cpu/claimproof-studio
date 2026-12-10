export default [
  {
    ignores: [
      "ui-src/**",
      ".git/**",
      "node_modules/**",
      "src/**",
      "cloud/**",
      "tests/**/*.py",
      "hooks/**/*.py"
    ]
  },
  {
    files: [
      "web/**/*.js",
      "tests/**/*.mjs",
      "scripts/**/*.mjs",
      "hooks/**/*.mjs"
    ],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
      globals: {
        window: "readonly",
        document: "readonly",
        navigator: "readonly",
        fetch: "readonly",
        URL: "readonly",
        URLSearchParams: "readonly",
        Blob: "readonly",
        HTMLElement: "readonly",
        HTMLButtonElement: "readonly",
        HTMLInputElement: "readonly",
        HTMLSelectElement: "readonly",
        HTMLTextAreaElement: "readonly",
        console: "readonly",
        process: "readonly",
        Buffer: "readonly",
        setTimeout: "readonly",
        clearTimeout: "readonly"
      }
    },
    rules: {
      "no-undef": "error",
      "no-unused-vars": ["error", { "argsIgnorePattern": "^_" }],
      "no-eval": "error",
      "no-implied-eval": "error",
      "eqeqeq": ["error", "always"]
    }
  }
];
