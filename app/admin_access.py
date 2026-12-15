"""用部署端数据库权限管理首批运营账号。"""

import argparse
from uuid import UUID

from sqlalchemy.orm import Session

from app.database import get_engine
from app.models.auth import AdminMembership, User
from app.routers.admin_auth import ADMIN_ROLE


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["grant", "revoke"])
    parser.add_argument("--user-id", type=UUID, required=True)
    args = parser.parse_args()

    with Session(get_engine()) as db, db.begin():
        user = db.get(User, args.user_id, with_for_update=True)
        if user is None:
            parser.error("账号不存在")
        membership = db.get(AdminMembership, user.id)
        if args.action == "grant":
            if user.password_hash is None:
                parser.error("该账号尚未设置密码")
            if membership is None:
                db.add(AdminMembership(user_id=user.id, role=ADMIN_ROLE))
            else:
                membership.role = ADMIN_ROLE
        elif membership is not None:
            # 外键级联删除后台会话，重新授予角色也不会恢复旧令牌。
            db.delete(membership)

    print(args.user_id)


if __name__ == "__main__":
    main()
