import js from '@eslint/js';
import globals from 'globals';
import unusedImports from 'eslint-plugin-unused-imports';
export default [
  { ignores: ['web/vendor/**', 'web/config.js'] },
  js.configs.recommended,
  { files: ['web/**/*.js', 'web/*.mjs'], languageOptions: { globals: { ...globals.browser, ...globals.node, L: 'readonly' } },
    plugins: { 'unused-imports': unusedImports },
    rules: { 'no-unused-vars': ['error', { args: 'none', caughtErrors: 'none', varsIgnorePattern: '^_' }], 'unused-imports/no-unused-imports': 'error' } },
];
