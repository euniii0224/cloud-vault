let csrf = ''

const $ = (id) => document.getElementById(id)
const MAX_FILE_SIZE = 25 * 1024 * 1024

// API 요청 및 오류 처리
async function api(path, options = {}) {
  const r = await fetch('/api/' + path, {
    ...options,
    headers: {
      'X-CSRF-Token': csrf,
      ...options.headers,
    },
  })

  // 업로드 용량 초과
  if (r.status === 413) {
    throw Error(
      '업로드 허용 용량을 초과했습니다. 더 작은 파일을 선택해 주세요.',
    )
  }

  // 요청 횟수 제한
  if (r.status === 429 || r.status === 503) {
    throw Error('요청을 처리할 수 없습니다. 잠시 후 다시 시도해 주세요.')
  }

  // 응답 형식 확인
  const contentType = r.headers.get('content-type') || ''

  if (!contentType.includes('application/json')) {
    throw Error(`서버 응답 오류 (HTTP ${r.status})`)
  }

  const data = await r.json()

  if (!r.ok) {
    throw Error(data.error || '요청 실패')
  }

  return data
}

// 사용자 세션 및 파일 목록 갱신
async function refresh() {
  const s = await api('session')
  csrf = s.csrf

  $('auth').hidden = !!s.username
  $('vault').hidden = !s.username

  if (!s.username) return

  $('welcome').textContent = s.username + '님의 저장소'

  const rows = await api('files')
  $('files').replaceChildren()

  for (const f of rows) {
    const row = document.createElement('div')
    row.className = 'row'

    const name = document.createElement('span')
    name.textContent = f.name + ' · ' + f.size + ' bytes'

    const link = document.createElement('a')
    link.href = '/api/files/' + f.id
    link.textContent = '다운로드'

    const del = document.createElement('button')
    del.textContent = '삭제'

    del.onclick = () =>
      run(async () => {
        if (confirm('삭제할까요?')) {
          await api('files/' + f.id, {
            method: 'DELETE',
          })

          await refresh()
        }
      })

    row.append(name, link, del)
    $('files').append(row)
  }

  if (!rows.length) {
    $('files').textContent = '저장된 파일이 없습니다.'
  }
}

// 공통 오류 처리
async function run(fn) {
  try {
    $('status').textContent = ''
    await fn()
  } catch (e) {
    $('status').textContent = e.message
  }
}

// 로그인 및 회원가입 정보
function credentials() {
  return {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      username: $('username').value,
      password: $('password').value,
    }),
  }
}

// 로그인
$('login').onsubmit = (e) => {
  e.preventDefault()

  run(async () => {
    await api('login', credentials())
    $('password').value = ''
    await refresh()
  })
}

// 회원가입
$('register').onclick = () =>
  run(async () => {
    await api('register', credentials())
    $('status').textContent = '가입 완료. 로그인하세요.'
  })

// 로그아웃
$('logout').onclick = () =>
  run(async () => {
    await api('logout', {
      method: 'POST',
    })

    await refresh()
  })

// 파일 업로드
$('upload').onsubmit = (e) => {
  e.preventDefault()

  run(async () => {
    const file = $('file').files[0]

    if (!file) {
      throw Error('업로드할 파일을 선택해 주세요.')
    }

    // 파일 용량 사전 검사
    if (file.size >= MAX_FILE_SIZE) {
      throw Error('25MiB 미만의 파일을 선택해 주세요.')
    }

    const body = new FormData()
    body.append('file', file)

    await api('files', {
      method: 'POST',
      body,
    })

    $('upload').reset()
    await refresh()

    $('status').textContent = '파일 업로드가 완료되었습니다.'
  })
}

run(refresh)
