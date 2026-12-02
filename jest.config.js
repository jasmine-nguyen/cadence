// App tests live next to their module as `<module>.test.ts(x)` under src/.
// Never put them under app/: Expo Router would treat them as screens.
module.exports = {
  preset: 'jest-expo',
  roots: ['<rootDir>/src'],
  moduleNameMapper: {
    '^@/(.*)$': '<rootDir>/src/$1',
    // Its ESM build (.mjs) isn't transformed by the preset; the CommonJS build loads as is.
    '^lucide-react-native$': '<rootDir>/node_modules/lucide-react-native/dist/cjs/lucide-react-native.js',
  },
};
