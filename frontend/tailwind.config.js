const { textSecurityUtilities } = require('./utils/typography.js')

/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    './app/**/*.{js,ts,jsx,tsx}',
    './pages/**/*.{js,ts,jsx,tsx}',
    './components/**/*.{js,ts,jsx,tsx}',
    './ee/**/*.{js,ts,jsx,tsx,mdx}',
    './utils/**/*.{js,ts}',
  ],
  safelist: ['border-t-neutral-500', 'border-t-amber-500', 'border-t-emerald-500', 'border-t-8'],
  // dark: applies under html.dark, or under neither class (system theme) when the OS is dark
  darkMode: [
    'variant',
    ['&:is(.dark *)', '@media (prefers-color-scheme: dark) { &:not(.light *) }'],
  ],
  theme: {
    fontSize: {
      '3xs': ['0.625rem', { lineHeight: '1rem' }],
      '2xs': ['0.75rem', { lineHeight: '1.25rem' }],
      xs: ['0.8125rem', { lineHeight: '1.5rem' }],
      sm: ['0.875rem', { lineHeight: '1.5rem' }],
      base: ['1rem', { lineHeight: '1.75rem' }],
      lg: ['1.125rem', { lineHeight: '1.75rem' }],
      xl: ['1.25rem', { lineHeight: '1.75rem' }],
      '2xl': ['1.5rem', { lineHeight: '2rem' }],
      '3xl': ['1.875rem', { lineHeight: '2.25rem' }],
      '4xl': ['2.25rem', { lineHeight: '2.5rem' }],
      '5xl': ['3rem', { lineHeight: '1' }],
      '6xl': ['3.75rem', { lineHeight: '1' }],
      '7xl': ['4.5rem', { lineHeight: '1' }],
      '8xl': ['6rem', { lineHeight: '1' }],
      '9xl': ['8rem', { lineHeight: '1' }],
    },
    typography: require('./utils/typography'),
    extend: {
      screens: {
        '1080p': '1920px',
      },
      colors: {
        primary: {
          200: '#f7ff73',
          300: '#f5ff59',
          400: '#f4ff40',
          500: '#f2ff26',
          600: '#f0ff0d',
          700: '#e4f200',
          800: '#ccd900',
          DEFAULT: '#f2ff26',
        },
      },
      boxShadow: {
        glow: '0 0 4px rgb(0 0 0 / 0.1)',
      },
      maxWidth: {
        lg: '33rem',
        '2xl': '40rem',
        '3xl': '50rem',
        '5xl': '66rem',
      },
      opacity: {
        1: '0.01',
        2.5: '0.025',
        7.5: '0.075',
        15: '0.15',
      },
      fontFamily: {
        sans: ['var(--font-inter)'],
        mono: ['var(--font-jetbrains-mono)'],
      },
      zIndex: {
        1: 1,
        5: 5,
      },
      keyframes: {
        // No end: the sidebar opens to its own width, which a drag may still be changing
        'sidebar-open': { from: { width: '4rem' } },
      },
    },
  },
  plugins: [
    require('@tailwindcss/typography'),
    textSecurityUtilities,
    function ({ addUtilities }) {
      addUtilities({
        '.scrollbar-hide': {
          '-ms-overflow-style': 'none', // IE/Edge
          'scrollbar-width': 'none', // Firefox
        },
        '.scrollbar-hide::-webkit-scrollbar': {
          display: 'none', // Chrome/Safari
        },
      })
    },
  ],
}
