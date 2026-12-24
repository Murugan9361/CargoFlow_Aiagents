import reactHooks from 'eslint-plugin-react-hooks'
import tseslint from 'typescript-eslint'

export default tseslint.config(
    { ignores: ['dist', 'design', 'screenshots', 'profile-*', 'src/api/schema.d.ts'] },
    ...tseslint.configs.recommended,
    {
        files: ['**/*.{ts,tsx}'],
        plugins: { 'react-hooks': reactHooks },
        rules: {
            // `_name` marks a parameter that is there for the shape of the call and is not read.
            '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
            // A hook after an early return, an `if`, a loop or a `&&` makes React throw error #300 or #310
            // ("rendered fewer / more hooks than during the previous render") and the page falls over.
            // This is an error: `npm run lint` fails on it, and so does the CI step that runs it.
            'react-hooks/rules-of-hooks': 'error',
            // A missing dependency shows stale data. It is a warning: it is reviewed, it does not block a build.
            'react-hooks/exhaustive-deps': 'warn',
        },
    },
)
