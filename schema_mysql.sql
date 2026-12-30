-- 방범앱 물리 스키마 (MySQL 8.0.16+)
-- 과제1 ERD에서 달라진 점은 README의 "ERD에서 바꾼 점" 참고
CREATE DATABASE IF NOT EXISTS safeapp CHARACTER SET utf8mb4;
USE safeapp;

CREATE TABLE USER_TB (
  user_id        VARCHAR(20)  NOT NULL COMMENT '회원ID',
  user_pw        VARCHAR(255) NOT NULL COMMENT '비밀번호 해시',
  user_name      VARCHAR(20)  NOT NULL COMMENT '이름',
  birth_date     DATE         NOT NULL COMMENT '생년월일',
  email          VARCHAR(100) NOT NULL COMMENT '이메일',
  parents_id     VARCHAR(20)  NULL     COMMENT '부모ID (자기참조)',
  created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '가입일',
  location_agree BOOLEAN      NOT NULL DEFAULT FALSE COMMENT '위치동의',
  parents_accepted BOOLEAN    NOT NULL DEFAULT FALSE COMMENT '보호자 수락 여부',
  phone          VARCHAR(13)  NULL     COMMENT '휴대전화',
  email_verified BOOLEAN      NOT NULL DEFAULT FALSE COMMENT '이메일 인증 여부',
  notify_agree   BOOLEAN      NOT NULL DEFAULT TRUE COMMENT '제보 결과 메일 수신',
  last_login_at  DATETIME     NULL     COMMENT '마지막 로그인',
  password_changed_at DATETIME NULL    COMMENT '비밀번호 변경일',
  -- MySQL에는 조건부 유니크 인덱스가 없어, 인증된 이메일만 담는 계산 컬럼에 유니크를 건다
  verified_email VARCHAR(100) GENERATED ALWAYS AS (IF(email_verified, email, NULL)) STORED,
  PRIMARY KEY (user_id),
  UNIQUE KEY UQ_USER_EMAIL (verified_email),
  CONSTRAINT FK_USER_PARENT FOREIGN KEY (parents_id) REFERENCES USER_TB (user_id) ON DELETE SET NULL
);

CREATE TABLE REPORT_TB (
  report_id       BIGINT       NOT NULL AUTO_INCREMENT COMMENT '제보번호',
  user_id         VARCHAR(20)  NULL     COMMENT '회원ID (탈퇴하면 NULL)',
  report_category VARCHAR(20)  NOT NULL COMMENT '카테고리',
  report_title    VARCHAR(50)  NOT NULL COMMENT '제목',
  report_content  TEXT         NOT NULL COMMENT '내용',
  report_location VARCHAR(255) NOT NULL COMMENT '위치 (위도,경도)',
  report_date     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '제보날짜',
  report_status   VARCHAR(20)  NOT NULL DEFAULT '대기' COMMENT '처리유무',
  PRIMARY KEY (report_id),
  CONSTRAINT FK_REPORT_USER FOREIGN KEY (user_id) REFERENCES USER_TB (user_id) ON DELETE SET NULL,
  CONSTRAINT CK_REPORT_STATUS CHECK (report_status IN ('대기', '진행', '완료'))
);

CREATE TABLE SESSION_TB (
  session_id   BIGINT      NOT NULL AUTO_INCREMENT COMMENT '세션ID',
  token_hash   CHAR(64)    NOT NULL COMMENT '로그인 토큰 해시',
  user_id      VARCHAR(20) NOT NULL COMMENT '회원ID',
  device       VARCHAR(50) NOT NULL COMMENT '기기',
  keep_login   BOOLEAN     NOT NULL COMMENT '로그인 유지',
  created_at   DATETIME    NOT NULL COMMENT '로그인 시각',
  last_used_at DATETIME    NOT NULL COMMENT '마지막 사용',
  expires_at   DATETIME    NOT NULL COMMENT '만료 시각',
  PRIMARY KEY (session_id),
  UNIQUE KEY UQ_SESSION_TOKEN (token_hash),
  CONSTRAINT FK_SESSION_USER FOREIGN KEY (user_id) REFERENCES USER_TB (user_id) ON DELETE CASCADE
);

CREATE TABLE VERIFY_TB (
  verify_id   VARCHAR(40)  NOT NULL COMMENT '인증ID',
  purpose     VARCHAR(10)  NOT NULL COMMENT '목적',
  email       VARCHAR(100) NOT NULL COMMENT '이메일',
  user_id     VARCHAR(20)  NULL     COMMENT '회원ID',
  code_hash   CHAR(64)     NOT NULL COMMENT '인증번호 해시',
  tries       INT          NOT NULL DEFAULT 0 COMMENT '입력 횟수',
  created_at  DATETIME     NOT NULL COMMENT '발송 시각',
  expires_at  DATETIME     NOT NULL COMMENT '만료 시각',
  verified_at DATETIME     NULL     COMMENT '인증 시각',
  PRIMARY KEY (verify_id),
  CONSTRAINT FK_VERIFY_USER FOREIGN KEY (user_id) REFERENCES USER_TB (user_id) ON DELETE CASCADE,
  CONSTRAINT CK_VERIFY_PURPOSE CHECK (purpose IN ('signup', 'find', 'reset', 'email'))
);

CREATE TABLE AGREEMENT_TB (
  agreement_id  BIGINT      NOT NULL AUTO_INCREMENT COMMENT '동의번호',
  user_id       VARCHAR(20) NOT NULL COMMENT '회원ID',
  agree_type    VARCHAR(10) NOT NULL COMMENT '약관 종류',
  agree_version VARCHAR(10) NOT NULL COMMENT '약관 버전',
  agreed        BOOLEAN     NOT NULL COMMENT '동의/철회',
  agreed_by     VARCHAR(20) NOT NULL COMMENT '동의한 사람 (만 14세 미만이면 보호자)',
  agreed_at     DATETIME    NOT NULL COMMENT '시각',
  PRIMARY KEY (agreement_id),
  CONSTRAINT FK_AGREEMENT_USER FOREIGN KEY (user_id) REFERENCES USER_TB (user_id) ON DELETE CASCADE,
  CONSTRAINT CK_AGREEMENT_TYPE CHECK (agree_type IN ('terms', 'privacy', 'location'))
);

CREATE TABLE CONTACT_TB (
  contact_id    BIGINT      NOT NULL AUTO_INCREMENT COMMENT '연락처번호',
  user_id       VARCHAR(20) NOT NULL COMMENT '회원ID',
  contact_name  VARCHAR(20) NOT NULL COMMENT '이름',
  contact_phone VARCHAR(13) NOT NULL COMMENT '전화번호',
  PRIMARY KEY (contact_id),
  CONSTRAINT FK_CONTACT_USER FOREIGN KEY (user_id) REFERENCES USER_TB (user_id) ON DELETE CASCADE
);

CREATE TABLE PLACE_TB (
  place_id        BIGINT        NOT NULL AUTO_INCREMENT COMMENT '장소번호',
  user_id         VARCHAR(20)   NOT NULL COMMENT '회원ID',
  place_name      VARCHAR(20)   NOT NULL COMMENT '이름',
  place_latitude  DECIMAL(10,7) NOT NULL COMMENT '위도',
  place_longitude DECIMAL(10,7) NOT NULL COMMENT '경도',
  PRIMARY KEY (place_id),
  CONSTRAINT FK_PLACE_USER FOREIGN KEY (user_id) REFERENCES USER_TB (user_id) ON DELETE CASCADE
);

CREATE TABLE LOCATION_TB (
  location_id     BIGINT        NOT NULL AUTO_INCREMENT COMMENT '위치ID',
  regist_id       VARCHAR(20)   NOT NULL COMMENT '자녀ID',
  child_latitude  DECIMAL(10,7) NOT NULL COMMENT '자녀위도',
  child_longitude DECIMAL(10,7) NOT NULL COMMENT '자녀경도',
  `timestamp`     TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '시각',
  PRIMARY KEY (location_id),
  KEY IX_LOCATION_CHILD (regist_id, location_id),
  KEY IX_LOCATION_TIME (`timestamp`),
  CONSTRAINT FK_LOCATION_USER FOREIGN KEY (regist_id) REFERENCES USER_TB (user_id) ON DELETE CASCADE
);

CREATE TABLE AREA_TB (
  area_id        BIGINT       NOT NULL AUTO_INCREMENT COMMENT '구역ID',
  area_latitude  DECIMAL(5,2) NOT NULL COMMENT '기준위도',
  area_longitude DECIMAL(5,2) NOT NULL COMMENT '기준경도',
  PRIMARY KEY (area_id),
  UNIQUE KEY UQ_AREA (area_latitude, area_longitude)
);

CREATE TABLE REGION_TB (
  region_name VARCHAR(30) NOT NULL COMMENT '시군구 이름',
  cctv_total  INT         NULL COMMENT '통합관제센터 카메라 대수 (모르면 NULL)',
  cctv_open   INT         NOT NULL DEFAULT 0 COMMENT '공개 파일에 있는 카메라 대수',
  PRIMARY KEY (region_name)
);

CREATE TABLE INFRA_TYPE_TB (
  type_id    VARCHAR(5)  NOT NULL COMMENT '유형ID',
  type_name  VARCHAR(20) NOT NULL COMMENT '유형명',
  type_point DECIMAL(5,1) NOT NULL COMMENT '배점 (train_score.py 학습값)',
  PRIMARY KEY (type_id),
  UNIQUE KEY UQ_TYPE_NAME (type_name)
);

CREATE TABLE INFRA_TB (
  infra_id        BIGINT        NOT NULL AUTO_INCREMENT COMMENT '인프라ID',
  type_id         VARCHAR(5)    NOT NULL COMMENT '유형ID',
  area_id         BIGINT        NOT NULL COMMENT '구역ID',
  infra_latitude  DECIMAL(10,7) NOT NULL COMMENT '위도',
  infra_longitude DECIMAL(10,7) NOT NULL COMMENT '경도',
  PRIMARY KEY (infra_id),
  KEY IX_INFRA_AREA (area_id, type_id),
  KEY IX_INFRA_POS (infra_latitude, infra_longitude),
  CONSTRAINT FK_INFRA_TYPE FOREIGN KEY (type_id) REFERENCES INFRA_TYPE_TB (type_id),
  CONSTRAINT FK_INFRA_AREA FOREIGN KEY (area_id) REFERENCES AREA_TB (area_id)
);

INSERT INTO INFRA_TYPE_TB VALUES ('T01', 'CCTV', 1), ('T02', '비상벨', 3), ('T03', '파출소', 5);

-- 구역 점수 (유도 속성). 같은 시설이 몰려 있을수록 하나가 더하는 점수가 줄어든다.
CREATE VIEW AREA_SCORE_VW AS
SELECT a.area_id, a.area_latitude, a.area_longitude,
       COALESCE(SUM(t.type_point * LN(1 + c.infra_count)), 0) AS area_score
FROM AREA_TB a
LEFT JOIN (SELECT area_id, type_id, COUNT(*) AS infra_count
           FROM INFRA_TB GROUP BY area_id, type_id) c ON c.area_id = a.area_id
LEFT JOIN INFRA_TYPE_TB t ON t.type_id = c.type_id
GROUP BY a.area_id, a.area_latitude, a.area_longitude;
