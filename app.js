const { randomUUID } = require('crypto');
const express = require('express');

const app = express();
const PORT = process.env.PORT || 3000;

app.set('view engine', 'ejs');
app.set('views', `${__dirname}/views`);
app.use(express.static(`${__dirname}/public`));
app.use(express.urlencoded({ extended: false }));

// ----- 데이터 -----
// DB 대신 배열에 저장한다. 서버를 다시 시작하면 아래 예시 글만 남는다.
// likedBy에는 좋아요를 누른 방문자의 ID가 들어간다.
const posts = [
  {
    id: 2,
    title: '두 번째 글입니다',
    author: '튜터',
    content: '글쓰기 버튼을 눌러 새 글을 남겨 보세요.',
    createdAt: '2026. 1. 2. 10:00',
    likedBy: new Set(),
    hates: 0,
  },
  {
    id: 1,
    title: '게시판에 오신 것을 환영합니다',
    author: '튜터',
    content: '이 게시판에 팀원들과 함께 기능을 추가해 보세요.',
    createdAt: '2026. 1. 1. 10:00',
    likedBy: new Set(),
    hates: 0,
  },
];
let nextId = 3;

function findPost(id) {
  return posts.find((post) => post.id === Number(id));
}

// 폼에서 넘어온 값의 앞뒤 공백을 없앤다.
function readForm(body = {}) {
  return {
    title: (body.title || '').trim(),
    author: (body.author || '').trim(),
    content: (body.content || '').trim(),
  };
}

function isEmpty(form) {
  return !form.title || !form.author || !form.content;
}

// 로그인이 없어서 쿠키에 저장한 ID로 방문자를 구분한다. 쿠키가 없으면 null을 돌려준다.
function getVisitorId(req) {
  const match = (req.get('cookie') || '').match(/(?:^|;\s*)visitorId=([0-9a-f-]{36})(?:;|$)/);
  return match ? match[1] : null;
}

// ----- 목록 -----
app.get('/', (req, res) => {
  res.render('list', { posts });
});

// ----- 글쓰기 -----
app.get('/posts/new', (req, res) => {
  res.render('form', { heading: '글쓰기', action: '/posts', post: {}, error: null });
});

app.post('/posts', (req, res) => {
  const form = readForm(req.body);
  if (isEmpty(form)) {
    return res.status(400).render('form', {
      heading: '글쓰기',
      action: '/posts',
      post: form,
      error: '모든 칸을 입력해 주세요.',
    });
  }

  const post = {
    id: nextId++,
    title: form.title,
    author: form.author,
    content: form.content,
    createdAt: new Date().toLocaleString('ko-KR', { dateStyle: 'medium', timeStyle: 'short', hourCycle: 'h23' }),
    likedBy: new Set(),
    hates: 0,
  };
  posts.unshift(post);
  res.redirect(`/posts/${post.id}`);
});

// ----- 상세 -----
app.get('/posts/:id', (req, res) => {
  const post = findPost(req.params.id);
  if (!post) return res.status(404).send('글을 찾을 수 없습니다.');
  res.render('detail', { post, liked: post.likedBy.has(getVisitorId(req)) });
});

// ----- 좋아요 -----
// 이미 누른 글이면 취소한다.
app.post('/posts/:id/like', (req, res) => {
  const post = findPost(req.params.id);
  if (!post) return res.status(404).send('글을 찾을 수 없습니다.');

  let visitorId = getVisitorId(req);
  if (!visitorId) {
    visitorId = randomUUID();
    res.cookie('visitorId', visitorId, { httpOnly: true, sameSite: 'lax', maxAge: 365 * 24 * 60 * 60 * 1000 });
  }

  if (!post.likedBy.delete(visitorId)) post.likedBy.add(visitorId);
  res.redirect(`/posts/${post.id}`);
});

// ----- 수정 -----
app.get('/posts/:id/edit', (req, res) => {
  const post = findPost(req.params.id);
  if (!post) return res.status(404).send('글을 찾을 수 없습니다.');
  res.render('form', { heading: '글 수정', action: `/posts/${post.id}/edit`, post, error: null });
});

app.post('/posts/:id/edit', (req, res) => {
  const post = findPost(req.params.id);
  if (!post) return res.status(404).send('글을 찾을 수 없습니다.');

  const form = readForm(req.body);
  if (isEmpty(form)) {
    return res.status(400).render('form', {
      heading: '글 수정',
      action: `/posts/${post.id}/edit`,
      post: form,
      error: '모든 칸을 입력해 주세요.',
    });
  }

  post.title = form.title;
  post.author = form.author;
  post.content = form.content;
  res.redirect(`/posts/${post.id}`);
});

// ----- 삭제 -----
app.post('/posts/:id/delete', (req, res) => {
  const index = posts.findIndex((post) => post.id === Number(req.params.id));
  if (index === -1) return res.status(404).send('글을 찾을 수 없습니다.');
  posts.splice(index, 1);
  res.redirect('/');
});

app.listen(PORT, () => {
  console.log(`게시판 실행 중: http://localhost:${PORT}`);
});
