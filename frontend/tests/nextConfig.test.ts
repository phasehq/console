export {}

const nextConfig = require('../next.config.js')

describe('redirects for links that have moved', () => {
  test('every moved link is registered, the narrower environment link before the wider', async () => {
    expect(await nextConfig.redirects()).toEqual([
      {
        source: '/:team/integrations/credentials',
        destination: '/:team/integrations',
        permanent: false,
      },
      {
        source:
          '/:team/apps/:app/environments/:env/:folder(access|environments|logs|settings|syncing|~)/:path*',
        destination: '/:team/apps/:app/~/:folder/:path*?envs=:env',
        permanent: false,
      },
      {
        source: '/:team/apps/:app/environments/:env/:path*',
        destination: '/:team/apps/:app/:path*?envs=:env',
        permanent: false,
      },
    ])
  })
})
