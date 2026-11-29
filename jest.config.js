// App tests live next to their module as `<module>.test.ts(x)` under src/.
// Never put them under app/: Expo Router would treat them as screens.
module.exports = {
  preset: 'jest-expo',
  roots: ['<rootDir>/src'],
  moduleNameMapper: { '^@/(.*)$': '<rootDir>/src/$1' },
};
