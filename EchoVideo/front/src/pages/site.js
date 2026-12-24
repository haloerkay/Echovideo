import catalog from './videos.json'
import { visitor } from './identity'

const videos = catalog.map(({ title, duration, category, file }, index) => {
  const cover = file.slice(7, -4)
  return {
    videoId: String(1001 + index), title, duration, category, userId: visitor.userId,
    nickName: visitor.nickname, avatar: visitor.avatar, description: title,
    fileUrl: process.env.BASE_URL + file, coverUrl: require('./covers/' + cover + '.jpg'),
    createTime: '2026-12-' + (18 - index).toString().padStart(2, '0') + ' 11:25:00',
    likeCount: 86 + index, coinCount: 12, favoriteCount: 35, commentCount: 0,
    viewCount: 21668 - index * 1353, bulletCount: 128 - index * 9,
    tags: JSON.stringify([category, '摄影']),
  }
})
const categories = [...new Set(videos.map(v => v.category))].map((categoryName, i) => ({ categoryId: i + 1, categoryName }))
const watched = new Map()
let offset = 0
function read(config) {
  const { url, params = {}, method } = config
  const data = typeof config.data === 'string' ? JSON.parse(config.data) : config.data || {}
  const keyword = String(params.keyword || '').trim()
  switch (url) {
    case '/user/online': return { coinCount: visitor.coinCount }
    case '/user/info': return { ...visitor }
    case '/user/followers/list':
    case '/user/following/list': return []
    case '/category': return categories
    case '/category/list': return videos.filter(v => v.category === categories[Number(params.categoryId || data.categoryId) - 1]?.categoryName)
    case '/search/user': return visitor.nickname.includes(keyword) ? [visitor] : []
    case '/searchAll':
    case '/search/video': return videos.filter(v => (v.title + v.tags + v.nickName).includes(keyword))
    case '/video/list': {
      if (Number(params.current) > 1) return []
      const list = [...videos.slice(offset), ...videos.slice(0, offset)]
      offset = (offset + 1) % videos.length
      return list
    }
    case '/video/submit/list': return videos
    case '/video/like/list': return videos.slice(2, 6)
    case '/video/coin/list': return videos.slice(4, 7)
    case '/video/favorite/list': return videos.slice(0, 5)
    case '/video/detail': {
      const video = videos.find(v => v.videoId === String(data.videoId))
      if (!video) throw new Error('体验版未收录这条视频')
      return { videoDetailsResponse: { ...video }, tripleActionResponse: {}, videoRecommendListResponse: videos.filter(v => v !== video) }
    }
    case '/video/comment/list': return []
    case '/video/bullets/window': {
      const lines = params.videoId === '1001'
        ? ['这片天空的颜色好漂亮', '水面的倒影也在动', '像一幅画一样']
        : ['这个镜头好有意思', '喜欢这个节奏']
      return { items: Number(params.bucket) ? [] : lines.map((text, i) => ({
        text, playbackTime: 1 + i * 3, userId: String(10002 + i), bulletId: String(2001 + i),
      })), hasMore: false }
    }
    case '/history':
      if (method === 'delete') watched.clear()
      return { items: [...watched.values()].reverse(), hasMore: false }
    default: {
      if (url.startsWith('/history/')) {
        const key = url.slice(9)
        const item = videos.find(v => v.videoId === key)
        if (method === 'delete') watched.delete(key)
        if (item && method === 'put') watched.set(key, { ...item, positionSeconds: data.seconds, watchedAt: new Date().toISOString() })
        return watched.get(key) || {}
      }
      throw new Error('在线体验仅供浏览，未提交任何操作')
    }
  }
}

// Never fall through to a live transport, including for unrecognised operations.
export async function demoAdapter(config) {
  try {
    return { config, status: 200, headers: {}, data: { code: 200, data: read(config) } }
  } catch (error) {
    const { ElMessage } = await import('element-plus')
    ElMessage.info(error.message)
    throw error
  }
}
