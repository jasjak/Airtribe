from rest_framework import serializers

from users.serializers import UserSerializer

from .models import Comment


class CommentSerializer(serializers.ModelSerializer):
    """Serializer for top-level comments and recursively nested threaded replies."""

    author_detail = UserSerializer(source="author", read_only=True)
    replies = serializers.SerializerMethodField()

    class Meta:
        model = Comment
        fields = [
            "id",
            "document",
            "author",
            "author_detail",
            "content",
            "parent",
            "created_at",
            "replies",
        ]
        read_only_fields = ["id", "author_detail", "created_at", "replies"]

    def get_replies(self, obj: Comment) -> list[dict]:
        replies_map = self.context.get("replies_by_parent")
        if replies_map is not None:
            children = replies_map.get(obj.id, [])
        else:
            children = obj.replies.select_related("author").order_by("created_at")
        return CommentSerializer(children, many=True, context=self.context).data

    def validate_content(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Comment content cannot be blank.")
        return cleaned

    def validate(self, attrs: dict) -> dict:
        document = attrs.get("document") or getattr(self.instance, "document", None)
        parent = attrs.get("parent")
        if parent is not None and document is not None and parent.document_id != document.id:
            raise serializers.ValidationError(
                {"parent": "Parent comment must belong to the same document."}
            )
        return attrs
