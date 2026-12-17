import tseslint from 'typescript-eslint'

export default tseslint.config(
    { ignores: ['dist', 'design', 'screenshots', 'src/api/schema.d.ts'] },
    ...tseslint.configs.recommended,
)
