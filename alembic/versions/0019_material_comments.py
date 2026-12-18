"""补充听力表及教材存储字段的数据库注释。"""
from alembic import op

revision = "0019_material_comments"
down_revision = "0018_material_storage"

COMMENTS = {
    "textbooks": {
        "object_key": "教材 PDF 在私有 S3 桶中的对象键，转存成功后写入",
        "download_url": "外部教材服务返回的 PDF 下载地址，转存至 S3 后清空"
    },
    "listenings": {
        "id": "本站听力任务 ID，前端用作查询和交卷凭据 ticket",
        "user_id": "所属用户 ID，查询和判分时校验账号归属",
        "job_id": "外部听力任务唯一编号，用于查询生成进度",
        "status": "任务状态，pending 排队中，running 处理中，succeeded 已完成，failed 生成失败",
        "next_poll": "下次允许轮询或重试转存的时间，任务结束后为空",
        "object_key": "听力 MP3 在私有 S3 桶中的对象键，转存成功后写入",
        "material": "处理中保存进度和阶段，完成后保存标题、题目、答案、解析、原文及逐句时间信息"
    }
}


def upgrade():
    op.create_table_comment("listenings", "用户听力生成任务，记录生成进度、音频存储位置和判分材料")
    for table, fields in COMMENTS.items():
        for field, comment in fields.items():
            op.alter_column(table, field, comment=comment)


def downgrade():
    op.drop_table_comment("listenings")
    for table, fields in COMMENTS.items():
        for field in fields:
            previous = "生成成功后的 PDF 下载地址，仅向所属账号返回" if field == "download_url" else None
            op.alter_column(table, field, comment=previous)
