from rest_framework.pagination import PageNumberPagination


class TaskPagination(PageNumberPagination):
    """Page-number pagination supporting ?page and ?page_size query parameters."""

    page_size = 10
    page_size_query_param = "page_size"
    max_page_size = 100
