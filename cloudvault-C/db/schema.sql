-- Cloud Vault DB 스키마 (C 담당)
-- app/main.py가 사용하는 테이블과 같은 구조. 컬럼 순서도 앱의 INSERT 순서와 같아야 함.
-- 실행: mariadb -u root -p < schema.sql

CREATE DATABASE IF NOT EXISTS cloudvault
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;   -- 한글 파일명이 깨지지 않도록 utf8mb4

USE cloudvault;

-- 사용자: id(UUID), 아이디, 비밀번호 해시
CREATE TABLE IF NOT EXISTS users (
  id            VARCHAR(36)  PRIMARY KEY,
  username      VARCHAR(80)  UNIQUE NOT NULL,
  password_hash VARCHAR(255) NOT NULL
) ENGINE=InnoDB;

-- 파일 정보: 실제 파일은 App VM의 vault-data 볼륨에 UUID 이름으로 저장되고,
-- DB에는 주인, 원래 파일명, 크기만 저장됨
CREATE TABLE IF NOT EXISTS files (
  id    VARCHAR(36)  PRIMARY KEY,
  owner VARCHAR(36)  NOT NULL,
  name  VARCHAR(255) NOT NULL,
  size  BIGINT       NOT NULL,
  FOREIGN KEY (owner) REFERENCES users(id)
) ENGINE=InnoDB;
