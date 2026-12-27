/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        vault: {
          bg: '#0b101b',
          panel: '#121a2a',
          card: '#182235',
          border: '#26344d',
        },
      },
    },
  },
  plugins: [],
};
