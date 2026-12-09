/** The limits of deletion, stated wherever the user deletes something (SPEC 9.1). */
export function DeleteCaveat() {
  return (
    <p className="caveat">
      삭제한 파일은 휴지통으로 보내지 않습니다. 다만 물리 디스크의 완전 소거와, 이미 외부 서비스(OpenAI·Pushover)로 보낸 데이터의 삭제는 보장할 수
      없습니다. 다른 프로그램이 잠근 파일은 삭제 대기로 두고 다음 실행 때 다시 시도합니다.
    </p>
  );
}
