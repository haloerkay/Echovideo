package com.orangecode.tianmu.service;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.orangecode.tianmu.mapper.UserMapper;
import com.orangecode.tianmu.model.entity.User;

/** Retain MyBatis-Plus lambdaQuery without booting website login and session services. */
public class UserService extends ServiceImpl<UserMapper, User> {}
