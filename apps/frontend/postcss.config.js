module.exports = {
  plugins: {
    // First, so that Tailwind sees the files `globals.css` imports as one.
    'postcss-import': {},
    tailwindcss: {},
    autoprefixer: {},
  },
};
