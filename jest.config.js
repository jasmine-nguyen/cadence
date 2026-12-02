// App tests live next to their module as `<module>.test.ts(x)` under src/.
// Never put them under app/: Expo Router would treat them as screens.
const { transform, transformIgnorePatterns } = require('jest-expo/jest-preset');

module.exports = {
  preset: 'jest-expo',
  roots: ['<rootDir>/src'],
  moduleNameMapper: { '^@/(.*)$': '<rootDir>/src/$1' },
  // The icon library ships ES modules as .mjs: transform those the way the preset does .js,
  // and add it to the preset's list of packages to transform.
  transform: { '\\.mjs$': transform['\\.[jt]sx?$'] },
  transformIgnorePatterns: [
    transformIgnorePatterns[0].replace('(?!(', '(?!(lucide-react-native|'),
    ...transformIgnorePatterns.slice(1),
  ],
};
