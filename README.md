# 게시판

Git 협업 실습용 기본 게시판입니다. 팀원들과 기능을 하나씩 추가해 보세요.

## 실행하기

[Node.js](https://nodejs.org) 20 이상이 필요합니다.

```
npm install
npm run dev
```

브라우저에서 http://localhost:3000 을 엽니다. 끌 때는 터미널에서 `Ctrl + C`를 누릅니다.

`npm run dev`로 켜면 `app.js`를 저장할 때마다 서버가 다시 시작됩니다. 화면 파일(`views`, `public`)은 브라우저를 새로고침하면 바뀝니다.

글은 DB가 아니라 서버 메모리에 저장됩니다. **서버가 다시 시작되면 작성한 글은 사라지고 예시 글만 남습니다.** 좋아요도 함께 초기화됩니다.

로그인이 없어서 좋아요는 브라우저 쿠키로 사람을 구분합니다. 한 브라우저에서 글마다 한 번만 누를 수 있고, 다시 누르면 취소됩니다.

## 들어 있는 기능

| 기능 | 주소 | 화면 파일 |
| --- | --- | --- |
| 글 목록 | `GET /` | `views/list.ejs` |
| 글 보기 | `GET /posts/:id` | `views/detail.ejs` |
| 글쓰기 | `GET /posts/new`, `POST /posts` | `views/form.ejs` |
| 글 수정 | `GET /posts/:id/edit`, `POST /posts/:id/edit` | `views/form.ejs` |
| 글 삭제 | `POST /posts/:id/delete` | 없음 |
| 좋아요, 좋아요 취소 | `POST /posts/:id/like` | `views/detail.ejs` |

## 폴더 구조

```
app.js              서버, 글 데이터, 모든 기능의 처리 코드
views/              화면(EJS)
  partials/         모든 화면이 함께 쓰는 위쪽 메뉴와 아래쪽
public/style.css    디자인
```
